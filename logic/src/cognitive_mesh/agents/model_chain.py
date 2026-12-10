"""Models for the LangChain employees: Bedrock first, then Gemini, one chain per role.

Each role (intent, research, writer, ...) gets an ordered list of models: its Bedrock model,
the Bedrock backup model, then Gemini with key failover. A model that fails for a provider
reason is skipped for a while by every agent, through the same `providers.HEALTH` the
Manager uses. A bug in our own request handling is raised, not hidden.

- Structured output: Bedrock models use function calling (gpt-oss wraps `json_schema`
  replies in Markdown fences, see BEDROCK_AGENTS_HANDOFF.md); Gemini keeps `json_schema`.
- Deep Agents: `fallback_middleware()` swaps the model inside the agent loop, and the
  agent's own structured-output strategy is chosen per model by LangChain.
- With LLM_PROVIDER=gemini a chain holds only the Gemini model, so behaviour is unchanged.
"""

import logging
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.exceptions import OutputParserException
from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import Runnable
from langchain_openai import ChatOpenAI
from langgraph.errors import GraphBubbleUp
from pydantic import SecretStr, ValidationError

from cognitive_mesh.agents.llm import (
    LLM_PROVIDER,
    MANAGER_TIMEOUT_SECONDS,
    MODEL_TIMEOUT_SECONDS,
    build_chat_model,
)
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

BEDROCK_PROVIDER_LABEL = "bedrock"  # recorded on drafts written by a Bedrock model
DEFAULT_CONTEXT_TOKENS = 128_000
# Deep Agents sizes its summarization from the model's context window.
CONTEXT_TOKENS = {"nvidia.nemotron-super-3-120b": 262_144}


@dataclass(frozen=True)
class Role:
    """How one employee calls its model."""

    name: str
    bedrock_setting: str  # Settings attribute holding this role's Bedrock model id
    max_tokens: int  # gpt-oss spends part of it on hidden reasoning
    temperature: float
    timeout_seconds: float = MODEL_TIMEOUT_SECONDS
    gemini_thinking: str | None = None


ROLES: dict[str, Role] = {
    r.name: r
    for r in (
        Role("intent", "bedrock_fast_model", 1500, 0.0, timeout_seconds=60.0),
        Role("research", "bedrock_research_model", 4000, 0.3),
        Role("writer", "bedrock_writer_model", 4000, 0.5),
        Role("review", "bedrock_writer_model", 3000, 0.0),
        Role("email", "bedrock_writer_model", 2500, 0.5, timeout_seconds=120.0),
        Role("summary", "bedrock_fast_model", 1500, 0.0, timeout_seconds=120.0),
        # Routing must never hold up the chat: short timeout, low thinking on Gemini.
        Role(
            "router", "bedrock_fast_model", 1000, 0.0,
            timeout_seconds=MANAGER_TIMEOUT_SECONDS, gemini_thinking="low",
        ),
    )
}


@dataclass(frozen=True)
class ModelOption:
    provider: str  # BEDROCK or GEMINI
    name: str
    model: BaseChatModel


# ---------- which model answered (recorded on drafts) ----------
@dataclass
class ModelUsage:
    calls: list[tuple[str, str, str]] = field(default_factory=list)  # (role, provider, model)

    def answered_by(self, role: str) -> tuple[str, str] | None:
        """(model, provider label) of the last successful call for this role."""
        for used_role, provider, model in reversed(self.calls):
            if used_role == role:
                return model, BEDROCK_PROVIDER_LABEL if provider == BEDROCK else LLM_PROVIDER
        return None


_USAGE: ContextVar[ModelUsage | None] = ContextVar("model_usage", default=None)


@contextmanager
def track_model_usage() -> Iterator[ModelUsage]:
    """Collects which models answered inside this block. The holder is mutated, never
    re-set, so calls made from copied contexts (LangChain tasks) are still recorded."""
    usage = ModelUsage()
    token = _USAGE.set(usage)
    try:
        yield usage
    finally:
        _USAGE.reset(token)


# ---------- the chain ----------
class ModelChain:
    """An ordered list of models for one role, skipping models that recently failed."""

    def __init__(
        self, role: str, options: Sequence[ModelOption], health: ProviderHealth = HEALTH
    ) -> None:
        if not options:
            raise ConfigurationError("No model key is configured (Bedrock or Gemini)")
        self.role = role
        self.options = tuple(options)
        self._health = health

    def ready(self) -> list[ModelOption]:
        ready = [o for o in self.options if self._health.available(o.provider, o.name)]
        return ready or list(self.options[-1:])  # all resting: still try the last resort

    @property
    def uses_bedrock(self) -> bool:
        return any(o.provider == BEDROCK for o in self.options)

    @property
    def primary(self) -> BaseChatModel:
        """The model to start with now (Gemini while Bedrock is resting)."""
        return self.ready()[0].model

    def skip(self, option: ModelOption, position: int, order: list[ModelOption]) -> bool:
        """An earlier failure in this call may have rested the whole provider."""
        is_last = position == len(order) - 1
        return not is_last and not self._health.available(option.provider, option.name)

    def move_on(self, option: ModelOption, exc: BaseException, is_last: bool) -> bool:
        if is_last or option.provider != BEDROCK:
            return False  # Gemini already tried every key; the last model's error is final
        rest = bedrock_rest(exc)
        if rest is not None:
            self._health.rest(option.provider, option.name, rest, exc)
            return True
        if isinstance(exc, (OutputParserException, ValidationError)):
            # The model answered in the wrong shape: try the next model for this call only.
            logger.warning(
                "%s: Bedrock model %s returned unusable output (%s); trying the next model",
                self.role, option.name, str(exc)[:200],
            )
            return True
        return False

    def succeeded(self, option: ModelOption) -> None:
        self._health.succeeded(option.provider, option.name)
        usage = _USAGE.get()
        if usage is not None:
            usage.calls.append((self.role, option.provider, option.name))
        if len(self.options) > 1:
            logger.info("%s answered by %s model %s", self.role, option.provider, option.name)

    def structured(self, schema: type[Any]) -> "StructuredChain":
        return StructuredChain(self, schema)

    def fallback_middleware(self) -> "ProviderFallbackMiddleware":
        return ProviderFallbackMiddleware(self)


class StructuredChain:
    """`with_structured_output` across the chain, with the method each provider needs."""

    def __init__(self, chain: ModelChain, schema: type[Any]) -> None:
        self._chain = chain
        self._runnables: dict[tuple[str, str], Runnable[Any, Any]] = {
            (o.provider, o.name): o.model.with_structured_output(
                schema, method="function_calling" if o.provider == BEDROCK else "json_schema"
            )
            for o in chain.options
        }

    async def ainvoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any:
        order = self._chain.ready()
        for position, option in enumerate(order):
            if self._chain.skip(option, position, order):
                continue
            is_last = position == len(order) - 1
            runnable = self._runnables[(option.provider, option.name)]
            try:
                result = await runnable.ainvoke(input, config, **kwargs)
            except GraphBubbleUp:
                raise
            except Exception as exc:
                if not self._chain.move_on(option, exc, is_last):
                    raise
                continue
            if result is None and not is_last:
                # Function calling with no tool call: the model ignored the schema.
                logger.warning(
                    "%s: %s model %s returned no structured answer; trying the next model",
                    self._chain.role, option.provider, option.name,
                )
                continue
            self._chain.succeeded(option)
            return result
        raise AssertionError("unreachable: the last model always returns or raises")


class ProviderFallbackMiddleware(AgentMiddleware):
    """Runs each agent model call on the first ready model of the chain, moving on when a
    provider fails. LangChain picks the structured-output strategy per model, so Bedrock
    models answer through a tool call and Gemini keeps its native JSON output."""

    def __init__(self, chain: ModelChain) -> None:
        super().__init__()
        self._chain = chain

    @property
    def name(self) -> str:
        return f"ProviderFallback[{self._chain.role}]"

    def wrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]
    ) -> ModelResponse:
        order = self._chain.ready()
        for position, option in enumerate(order):
            if self._chain.skip(option, position, order):
                continue
            try:
                response = handler(request.override(model=option.model))
            except GraphBubbleUp:
                raise
            except Exception as exc:
                if not self._chain.move_on(option, exc, position == len(order) - 1):
                    raise
                continue
            self._chain.succeeded(option)
            return response
        raise AssertionError("unreachable: the last model always returns or raises")

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> ModelResponse:
        order = self._chain.ready()
        for position, option in enumerate(order):
            if self._chain.skip(option, position, order):
                continue
            try:
                response = await handler(request.override(model=option.model))
            except GraphBubbleUp:
                raise
            except Exception as exc:
                if not self._chain.move_on(option, exc, position == len(order) - 1):
                    raise
                continue
            self._chain.succeeded(option)
            return response
        raise AssertionError("unreachable: the last model always returns or raises")


# ---------- building ----------
def bedrock_chat_model(settings: Settings, model: str, role: Role) -> ChatOpenAI:
    """A Bedrock model on the OpenAI-compatible Mantle route (Chat Completions only).

    SDK retries are off: a failure moves to the next model at once, and 429 on this
    account means a quota of 0, which retrying can't fix.
    """
    tuning = bedrock_tuning(model, role.max_tokens)
    kwargs: dict[str, Any] = {}
    if tuning.reasoning_effort:
        kwargs["reasoning_effort"] = tuning.reasoning_effort
    return ChatOpenAI(
        model=model,
        base_url=settings.bedrock_base_url,
        api_key=SecretStr(settings.aws_bearer_token_bedrock.strip()),
        use_responses_api=False,
        max_retries=0,
        timeout=role.timeout_seconds,
        max_tokens=tuning.max_tokens,
        temperature=role.temperature,
        profile={"max_input_tokens": CONTEXT_TOKENS.get(model, DEFAULT_CONTEXT_TOKENS)},
        **kwargs,
    )


def build_model_chain(
    settings: Settings, role: str, gemini: BaseChatModel | None = None
) -> ModelChain:
    """The models one employee tries, in order. `gemini` lets roles share one Gemini model."""
    spec = ROLES[role]
    options: list[ModelOption] = []
    if settings.uses_bedrock:
        names = (getattr(settings, spec.bedrock_setting), settings.bedrock_backup_model)
        for name in dict.fromkeys(n.strip() for n in names if n and n.strip()):
            options.append(ModelOption(BEDROCK, name, bedrock_chat_model(settings, name, spec)))
    if settings.gemini_backs_up:
        if gemini is None or spec.gemini_thinking:
            gemini = build_chat_model(
                settings, thinking_level=spec.gemini_thinking,
                timeout_seconds=spec.timeout_seconds,
            )
        options.append(ModelOption(GEMINI, settings.llm_model, gemini))
    return ModelChain(role, options)


def structured(model: "BaseChatModel | ModelChain", schema: type[Any]) -> Any:
    """Structured output for an employee, from a chain or (in tests) a plain model."""
    if isinstance(model, ModelChain):
        return model.structured(schema)
    return model.with_structured_output(schema, method="json_schema")
