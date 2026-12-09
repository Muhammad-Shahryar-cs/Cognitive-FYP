"""Gemini for the Manager, through Google's OpenAI-compatible endpoint, with key failover.

The key pool is shared with the LangChain models (`shared_key_pool`), so a key that runs out
for one agent is rested for all of them.
"""

import logging
from collections.abc import AsyncIterator, Sequence
from typing import Any

import openai
from agents import Model, OpenAIChatCompletionsModel
from openai import AsyncOpenAI

from cognitive_mesh.agents.key_pool import KeyPool, shared_key_pool
from cognitive_mesh.agents.llm import BAD_KEY_COOLDOWN_SECONDS, DEFAULT_QUOTA_COOLDOWN_SECONDS
from cognitive_mesh.config import Settings
from cognitive_mesh.services.errors import ConfigurationError

logger = logging.getLogger(__name__)

GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
REQUEST_TIMEOUT_SECONDS = 45.0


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
        last: BaseException | None = None
        for index in self._pool.order():
            try:
                response = await self._models[index].get_response(*args, **kwargs)
            except Exception as exc:
                if not self._fail_over(index, exc):
                    raise
                last = exc
                continue
            self._pool.succeeded(index)
            return response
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


def build_manager_model(settings: Settings) -> Model:
    """One OpenAI-compatible Gemini client per configured key. SDK retries are off: failover
    and the legacy fallback handle errors, rather than silent minutes of backoff."""
    keys = settings.google_api_keys
    if not keys:
        raise ConfigurationError("GOOGLE_API_KEY is not configured")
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
