"""The Manager's model: Bedrock models first, then Gemini, all through OpenAI-compatible
Chat Completions.

Order: the Bedrock manager model, the Bedrock backup model, then Gemini with key failover.
A model that fails for a provider reason (blocked account, no quota, server or network
error) is skipped for a while by every agent (`providers.HEALTH`); a bug in our own request
handling is raised, not hidden. Gemini's key pool is shared with the LangChain models
(`shared_key_pool`), so a key that runs out for one agent is rested for all of them.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any

import openai
from agents import Model, ModelSettings, OpenAIChatCompletionsModel
from openai import AsyncOpenAI
from openai.types.shared import Reasoning

from cognitive_mesh.agents.key_pool import KeyPool, shared_key_pool
from cognitive_mesh.agents.llm import BAD_KEY_COOLDOWN_SECONDS, DEFAULT_QUOTA_COOLDOWN_SECONDS
from cognitive_mesh.agents.providers import (
    BEDROCK,
    GEMINI,
    HEALTH,
    ProviderHealth,
    bedrock_rest,
    bedrock_tuning,
)
from cognitive_mesh.config import Settings
from cognitive_mesh.services.errors import ConfigurationError

logger = logging.getLogger(__name__)

GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
REQUEST_TIMEOUT_SECONDS = 45.0
MANAGER_MAX_TOKENS = 2000  # gpt-oss reasoning counts against it; replies are short


def key_cooldown_seconds(exc: BaseException) -> float | None:
    """How long to rest a key after this error, or None when another key would not help."""
    if isinstance(exc, openai.RateLimitError):
        retry_after = exc.response.headers.get("retry-after") if exc.response else None
        try:
            return float(retry_after) if retry_after else DEFAULT_QUOTA_COOLDOWN_SECONDS
        except ValueError:
            return DEFAULT_QUOTA_COOLDOWN_SECONDS
    if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return BAD_KEY_COOLDOWN_SECONDS
    if isinstance(exc, openai.BadRequestError) and "API_KEY_INVALID" in str(exc):
        return BAD_KEY_COOLDOWN_SECONDS
    return None  # 5xx, network and schema errors are not caused by the key


BUSY_RETRY_SECONDS = 3.0  # one pause before trying every key again when the model is busy


def is_busy(exc: BaseException) -> bool:
    """A temporary server-side error ("high demand", 5xx, network): worth trying again."""
    if isinstance(exc, (openai.APIConnectionError, openai.APITimeoutError)):
        return True
    return isinstance(exc, openai.APIStatusError) and exc.status_code in (500, 502, 503, 504)


class FailoverModel(Model):
    """Tries each key's model in the pool's order. A stream switches keys only before its
    first event, so a reply is never spliced from two attempts."""

    def __init__(self, models: Sequence[Model], pool: KeyPool) -> None:
        if not models:
            raise ConfigurationError("No model is configured")
        self._models = list(models)
        self._pool = pool

    def _fail_over(self, index: int, exc: BaseException) -> bool:
        seconds = key_cooldown_seconds(exc)
        if seconds is None:
            return False
        self._pool.cool_down(index, seconds)
        logger.warning("Manager key #%d is unavailable; resting it for %.0fs", index + 1, seconds)
        return True

    async def get_response(self, *args: Any, **kwargs: Any) -> Any:
        """Every key in order. A busy model ("high demand", 5xx) moves to the next key without
        resting it; if no key answered and one was busy, one short pause and one more pass."""
        last: BaseException | None = None
        for attempt in range(2):
            if attempt:
                logger.warning("Gemini is busy on every key; trying again in %.0fs",
                               BUSY_RETRY_SECONDS)
                await asyncio.sleep(BUSY_RETRY_SECONDS)
            saw_busy = False
            for index in self._pool.order():
                try:
                    response = await self._models[index].get_response(*args, **kwargs)
                except Exception as exc:
                    if is_busy(exc):
                        saw_busy = True
                        logger.warning("Manager key #%d: model busy (%s)", index + 1,
                                       type(exc).__name__)
                    elif not self._fail_over(index, exc):
                        raise
                    last = exc
                    continue
                self._pool.succeeded(index)
                return response
            if not saw_busy:
                break
        assert last is not None
        raise last

    async def stream_response(self, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:  # type: ignore[override]
        last: BaseException | None = None
        for index in self._pool.order():
            started = False
            try:
                async for event in self._models[index].stream_response(*args, **kwargs):
                    started = True
                    yield event
            except Exception as exc:
                if started or not self._fail_over(index, exc):
                    raise
                last = exc
                continue
            self._pool.succeeded(index)
            return
        assert last is not None
        raise last

    async def close(self) -> None:
        for model in self._models:
            await model.close()


@dataclass(frozen=True)
class Candidate:
    """One model in the chain. `settings` override the agent's settings for this model only."""

    provider: str
    name: str
    model: Model
    settings: ModelSettings | None = None


class ChainModel(Model):
    """Tries each candidate in order, skipping resting ones. Moves on only after a provider
    failure; a stream moves on only before its first event, so a reply is never spliced."""

    def __init__(self, candidates: Sequence[Candidate], health: ProviderHealth = HEALTH) -> None:
        if not candidates:
            raise ConfigurationError("No model is configured")
        self._candidates = list(candidates)
        self._health = health

    def _order(self) -> list[Candidate]:
        ready = [c for c in self._candidates if self._health.available(c.provider, c.name)]
        return ready or self._candidates[-1:]  # all resting: still try the last resort

    def _rested_during_call(
        self, candidate: Candidate, position: int, order: list[Candidate]
    ) -> bool:
        """An earlier failure in this call may have rested the whole provider."""
        is_last = position == len(order) - 1
        return not is_last and not self._health.available(candidate.provider, candidate.name)

    def _move_on(self, candidate: Candidate, exc: BaseException, is_last: bool) -> bool:
        if is_last:
            return False
        if candidate.provider == BEDROCK:
            rest = bedrock_rest(exc)
            if rest is None:
                return False
            self._health.rest(candidate.provider, candidate.name, rest, exc)
            return True
        # Gemini's own FailoverModel has already tried every key; anything after it is a
        # different provider, so move on for provider errors only.
        return isinstance(exc, (openai.APIStatusError, openai.APIConnectionError))

    @staticmethod
    def _call(
        candidate: Candidate, args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> tuple[tuple[Any, ...], dict[str, Any]]:
        """The call's arguments with this candidate's settings merged in. The SDK may pass
        model_settings by position (third) or by keyword, depending on its version."""
        if candidate.settings is None:
            return args, kwargs
        if "model_settings" in kwargs:
            base: ModelSettings = kwargs["model_settings"]
            return args, {**kwargs, "model_settings": base.resolve(candidate.settings)}
        if len(args) > 2:
            return (*args[:2], args[2].resolve(candidate.settings), *args[3:]), kwargs
        return args, kwargs

    async def get_response(self, *args: Any, **kwargs: Any) -> Any:
        order = self._order()
        for position, candidate in enumerate(order):
            if self._rested_during_call(candidate, position, order):
                continue
            try:
                call_args, call_kwargs = self._call(candidate, args, kwargs)
                response = await candidate.model.get_response(*call_args, **call_kwargs)
            except Exception as exc:
                if not self._move_on(candidate, exc, position == len(order) - 1):
                    raise
                continue
            self._health.succeeded(candidate.provider, candidate.name)
            logger.info("Manager answered by %s model %s", candidate.provider, candidate.name)
            return response
        raise AssertionError("unreachable")

    async def stream_response(self, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:  # type: ignore[override]
        order = self._order()
        for position, candidate in enumerate(order):
            if self._rested_during_call(candidate, position, order):
                continue
            started = False
            try:
                call_args, call_kwargs = self._call(candidate, args, kwargs)
                stream = candidate.model.stream_response(*call_args, **call_kwargs)
                async for event in stream:
                    started = True
                    yield event
            except Exception as exc:
                if started or not self._move_on(candidate, exc, position == len(order) - 1):
                    raise
                continue
            self._health.succeeded(candidate.provider, candidate.name)
            return

    async def close(self) -> None:
        for candidate in self._candidates:
            await candidate.model.close()


def _gemini_model(settings: Settings) -> Model:
    """One OpenAI-compatible Gemini client per configured key, with key failover."""
    keys = settings.google_api_keys
    name = settings.manager_model or settings.llm_model
    models = [
        OpenAIChatCompletionsModel(
            model=name,
            openai_client=AsyncOpenAI(
                api_key=key,
                base_url=GEMINI_OPENAI_BASE_URL,
                max_retries=0,
                timeout=REQUEST_TIMEOUT_SECONDS,
            ),
        )
        for key in keys
    ]
    return FailoverModel(models, shared_key_pool(keys))


def _bedrock_candidates(settings: Settings) -> list[Candidate]:
    client = AsyncOpenAI(
        api_key=settings.aws_bearer_token_bedrock.strip(),
        base_url=settings.bedrock_base_url,
        max_retries=0,
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    names = dict.fromkeys(
        n.strip() for n in (settings.bedrock_manager_model, settings.bedrock_backup_model)
    )
    candidates = []
    for name in (n for n in names if n):
        tuning = bedrock_tuning(name, MANAGER_MAX_TOKENS)
        reasoning = Reasoning(effort=tuning.reasoning_effort) if tuning.reasoning_effort else None  # type: ignore[arg-type]
        candidates.append(
            Candidate(
                BEDROCK,
                name,
                OpenAIChatCompletionsModel(model=name, openai_client=client),
                ModelSettings(max_tokens=tuning.max_tokens, reasoning=reasoning),
            )
        )
    return candidates


def build_manager_model(settings: Settings) -> Model:
    """SDK retries are off: the chain and the legacy fallback handle errors, rather than
    silent minutes of backoff."""
    candidates = _bedrock_candidates(settings) if settings.uses_bedrock else []
    if settings.gemini_backs_up:
        gemini = _gemini_model(settings)
        if not candidates:
            return gemini  # Gemini only: exactly the earlier behaviour
        candidates.append(Candidate(GEMINI, settings.manager_model or settings.llm_model, gemini))
    if not candidates:
        raise ConfigurationError("No model key is configured (Bedrock or Gemini)")
    return ChainModel(candidates)
