"""Which model to try next: Bedrock models first, then Gemini, skipping ones that just failed.

Shared by the Manager (Agents SDK) and the LangChain employees, so a Bedrock outage noticed by
one agent is skipped by all of them instead of failing on every call. Holds names and timers
only, never a key.

Error meanings on Bedrock's Mantle route (BEDROCK_AGENTS_HANDOFF.md, section 2.3):
- "Access to Bedrock models is not allowed for this account", 401, 403: the whole account or
  key is blocked, so every Bedrock model is skipped for an hour.
- 429 on this account means a quota of 0, not a busy minute: retrying won't help.
- 404: the model id is not served here.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import openai

logger = logging.getLogger(__name__)

BEDROCK = "bedrock"
GEMINI = "gemini"
ACCOUNT_BLOCKED_SECONDS = 3600.0
MODEL_MISSING_SECONDS = 3600.0
NO_QUOTA_SECONDS = 600.0
REJECTED_REQUEST_SECONDS = 600.0
SERVER_ERROR_SECONDS = 60.0
NETWORK_ERROR_SECONDS = 30.0
_ACCOUNT_BLOCKED_TEXT = ("not allowed for this account", "error 002")


@dataclass(frozen=True)
class Rest:
    """Rest one model, or every model of the provider, for some seconds."""

    seconds: float
    whole_provider: bool = False


def bedrock_rest(exc: BaseException) -> Rest | None:
    """How long to skip Bedrock after this error, or None if it is not a Bedrock failure."""
    if isinstance(exc, openai.APIConnectionError):  # includes APITimeoutError
        return Rest(NETWORK_ERROR_SECONDS)
    if not isinstance(exc, openai.APIStatusError):
        return None
    text = str(exc).lower()
    if exc.status_code in (401, 403) or any(t in text for t in _ACCOUNT_BLOCKED_TEXT):
        return Rest(ACCOUNT_BLOCKED_SECONDS, whole_provider=True)
    if exc.status_code == 404:
        return Rest(MODEL_MISSING_SECONDS)
    if exc.status_code == 429:
        return Rest(NO_QUOTA_SECONDS)
    if exc.status_code >= 500:
        return Rest(SERVER_ERROR_SECONDS)
    # Any other 4xx: this model rejected the request shape (for example a tool schema). The
    # next model or Gemini may accept it; the warning keeps the cause visible.
    return Rest(REJECTED_REQUEST_SECONDS)


@dataclass
class ProviderHealth:
    """Process-wide memory of which models are resting, keyed by provider and model name."""

    clock: Callable[[], float] = time.monotonic
    _ready_at: dict[str, float] = field(default_factory=dict)

    def available(self, provider: str, model: str) -> bool:
        now = self.clock()
        return all(self._ready_at.get(k, 0.0) <= now for k in (provider, f"{provider}:{model}"))

    def rest(self, provider: str, model: str, rest: Rest, exc: BaseException) -> None:
        key = provider if rest.whole_provider else f"{provider}:{model}"
        self._ready_at[key] = max(self._ready_at.get(key, 0.0), self.clock() + rest.seconds)
        scope = f"every {provider} model" if rest.whole_provider else f"{provider} model {model}"
        logger.warning(
            "Skipping %s for %.0fs after %s: %s",
            scope, rest.seconds, type(exc).__name__, str(exc)[:200],
        )

    def succeeded(self, provider: str, model: str) -> None:
        self._ready_at.pop(f"{provider}:{model}", None)
        self._ready_at.pop(provider, None)


HEALTH = ProviderHealth()


@dataclass(frozen=True)
class ModelTuning:
    """Per-model request settings for Bedrock's Chat Completions route."""

    max_tokens: int
    reasoning_effort: str | None = None  # only gpt-oss accepts it


def bedrock_tuning(model: str, max_tokens: int, effort: str = "low") -> ModelTuning:
    """gpt-oss spends part of max_tokens on hidden reasoning, so it never runs at "high"
    (it ran out of tokens and replied with nothing in testing)."""
    if model.startswith("openai.gpt-oss"):
        return ModelTuning(max_tokens=max_tokens, reasoning_effort=effort)
    return ModelTuning(max_tokens=max_tokens)
