"""Bedrock first, Gemini as fallback: which errors move on, what is skipped, and settings."""

from typing import Any

import httpx
import openai
import pytest
from agents import Model, ModelSettings
from openai.types.shared import Reasoning

from cognitive_mesh.agents.providers import (
    ACCOUNT_BLOCKED_SECONDS,
    BEDROCK,
    GEMINI,
    NO_QUOTA_SECONDS,
    ProviderHealth,
    Rest,
    bedrock_rest,
    bedrock_tuning,
)
from cognitive_mesh.config import Settings
from cognitive_mesh.manager.model import Candidate, ChainModel, FailoverModel, build_manager_model
from cognitive_mesh.services.errors import ConfigurationError


def status_error(code: int, text: str) -> openai.APIStatusError:
    response = httpx.Response(code, request=httpx.Request("POST", "https://bedrock.test/v1"))
    return openai.APIStatusError(text, response=response, body=None)


BLOCKED = status_error(400, "Error 002: Access to Bedrock models is not allowed for this account")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeModel(Model):
    def __init__(self, name: str, error: BaseException | None = None) -> None:
        self.name, self.error = name, error
        self.settings: list[ModelSettings] = []

    async def get_response(self, *args: Any, **kwargs: Any) -> Any:
        self.settings.append(args[2])
        if self.error is not None:
            raise self.error
        return f"answer from {self.name}"

    async def stream_response(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        self.settings.append(args[2])
        if self.error is not None:
            raise self.error
        yield f"event from {self.name}"

    async def close(self) -> None:
        return None


def call_args(settings: ModelSettings | None = None) -> tuple[Any, ...]:
    return ("system", "hi", settings or ModelSettings(temperature=0.2), [], None, [], None)


def chain(*models: tuple[str, FakeModel], clock: Clock | None = None) -> ChainModel:
    health = ProviderHealth(clock=clock or Clock())
    return ChainModel([Candidate(p, m.name, m) for p, m in models], health)


# ---------- which errors move on ----------
@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (BLOCKED, Rest(ACCOUNT_BLOCKED_SECONDS, whole_provider=True)),
        (status_error(401, "Invalid bearer token"), Rest(ACCOUNT_BLOCKED_SECONDS, True)),
        (status_error(429, "Too many tokens per day"), Rest(NO_QUOTA_SECONDS)),
        (status_error(503, "unavailable"), Rest(60.0)),
        (status_error(404, "The model does not exist"), Rest(3600.0)),
        (ValueError("our own bug"), None),
    ],
)
def test_bedrock_errors_are_classified(error: BaseException, expected: Rest | None) -> None:
    assert bedrock_rest(error) == expected


async def test_a_blocked_account_falls_back_to_gemini_and_is_then_skipped() -> None:
    clock = Clock()
    oss, glm, gemini = FakeModel("gpt-oss", BLOCKED), FakeModel("glm"), FakeModel("gemini")
    model = chain((BEDROCK, oss), (BEDROCK, glm), (GEMINI, gemini), clock=clock)

    assert await model.get_response(*call_args()) == "answer from gemini"
    assert len(glm.settings) == 0  # the whole Bedrock account was rested, not just one model

    assert await model.get_response(*call_args()) == "answer from gemini"
    assert len(oss.settings) == 1  # not called again while resting

    clock.now += ACCOUNT_BLOCKED_SECONDS + 1
    oss.error = None
    assert await model.get_response(*call_args()) == "answer from gpt-oss"


async def test_one_missing_model_moves_to_the_backup_model() -> None:
    oss = FakeModel("gpt-oss", status_error(404, "does not exist"))
    glm, gemini = FakeModel("glm"), FakeModel("gemini")
    model = chain((BEDROCK, oss), (BEDROCK, glm), (GEMINI, gemini))
    assert await model.get_response(*call_args()) == "answer from glm"
    assert len(gemini.settings) == 0


async def test_our_own_bug_is_raised_not_hidden() -> None:
    model = chain((BEDROCK, FakeModel("gpt-oss", ValueError("bug"))), (GEMINI, FakeModel("g")))
    with pytest.raises(ValueError, match="bug"):
        await model.get_response(*call_args())


async def test_the_last_model_raises_its_own_error() -> None:
    model = chain((BEDROCK, FakeModel("gpt-oss", BLOCKED)))
    with pytest.raises(openai.APIStatusError):
        await model.get_response(*call_args())


async def test_a_stream_falls_back_before_its_first_event() -> None:
    model = chain((BEDROCK, FakeModel("gpt-oss", BLOCKED)), (GEMINI, FakeModel("gemini")))
    events = [e async for e in model.stream_response(*call_args())]
    assert events == ["event from gemini"]


# ---------- per-model settings ----------
async def test_only_gpt_oss_gets_a_reasoning_effort() -> None:
    oss = FakeModel("gpt-oss", BLOCKED)
    gemini = FakeModel("gemini")
    tuned = ModelSettings(max_tokens=2000, reasoning=Reasoning(effort="low"))
    model = ChainModel(
        [Candidate(BEDROCK, "gpt-oss", oss, tuned), Candidate(GEMINI, "gemini", gemini)],
        ProviderHealth(clock=Clock()),
    )
    await model.get_response(*call_args())
    sent_to_oss, sent_to_gemini = oss.settings[0], gemini.settings[0]
    assert sent_to_oss.reasoning is not None and sent_to_oss.reasoning.effort == "low"
    assert sent_to_oss.max_tokens == 2000 and sent_to_oss.temperature == 0.2  # merged
    assert sent_to_gemini.reasoning is None and sent_to_gemini.max_tokens is None


def test_tuning_keeps_reasoning_for_gpt_oss_only() -> None:
    assert bedrock_tuning("openai.gpt-oss-120b", 2000).reasoning_effort == "low"
    assert bedrock_tuning("nvidia.nemotron-nano-3-30b", 2000).reasoning_effort is None


# ---------- building the Manager's model from settings ----------
def make_settings(**values: Any) -> Settings:
    base: dict[str, Any] = {
        "google_api_key": "", "google_api_key_numbered": (), "aws_bearer_token_bedrock": "",
    }
    return Settings(_env_file=None, **{**base, **values})  # type: ignore[call-arg]


def test_gemini_only_keeps_the_earlier_model() -> None:
    model = build_manager_model(make_settings(google_api_key="g1"))
    assert isinstance(model, FailoverModel)


def test_bedrock_first_then_backup_then_gemini() -> None:
    settings = make_settings(
        llm_provider="bedrock", aws_bearer_token_bedrock="token", google_api_key="g1"
    )
    model = build_manager_model(settings)
    assert isinstance(model, ChainModel)
    assert [(c.provider, c.name) for c in model._candidates] == [
        (BEDROCK, "openai.gpt-oss-120b"),
        (BEDROCK, "zai.glm-4.7-flash"),
        (GEMINI, settings.llm_model),
    ]
    assert settings.bedrock_base_url == "https://bedrock-mantle.us-east-1.api.aws/v1"


def test_no_gemini_fallback_when_turned_off() -> None:
    settings = make_settings(
        llm_provider="bedrock", aws_bearer_token_bedrock="token", google_api_key="g1",
        llm_fallback="none",
    )
    model = build_manager_model(settings)
    assert isinstance(model, ChainModel)
    assert {c.provider for c in model._candidates} == {BEDROCK}


def test_bedrock_without_a_token_uses_gemini() -> None:
    settings = make_settings(llm_provider="bedrock", google_api_key="g1")
    assert isinstance(build_manager_model(settings), FailoverModel)


def test_no_key_at_all_is_a_configuration_error() -> None:
    with pytest.raises(ConfigurationError):
        build_manager_model(make_settings(llm_provider="bedrock"))


# ---------- how the SDK calls the model (live bug, 2026-12-10) ----------
class KwargsModel(FakeModel):
    """Records model_settings passed by keyword, as the Agents SDK runner does."""

    async def get_response(self, *args: Any, **kwargs: Any) -> Any:
        self.settings.append(kwargs["model_settings"])
        if self.error is not None:
            raise self.error
        return f"answer from {self.name}"


async def test_candidate_settings_merge_when_the_sdk_passes_keywords() -> None:
    oss = KwargsModel("gpt-oss")
    model = ChainModel(
        [Candidate(BEDROCK, "gpt-oss", oss, ModelSettings(max_tokens=2000))],
        ProviderHealth(clock=Clock()),
    )
    answer = await model.get_response(
        system_instructions="system", input="hi",
        model_settings=ModelSettings(temperature=0.2), tools=[], output_schema=None,
        handoffs=[], tracing=None, previous_response_id=None, conversation_id=None, prompt=None,
    )
    assert answer == "answer from gpt-oss"
    assert oss.settings[0].max_tokens == 2000 and oss.settings[0].temperature == 0.2


async def test_a_busy_gemini_tries_the_next_key_then_waits_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cognitive_mesh.agents.key_pool import KeyPool
    from cognitive_mesh.manager import model as manager_model

    pauses: list[float] = []

    async def no_sleep(seconds: float) -> None:
        pauses.append(seconds)

    monkeypatch.setattr(manager_model.asyncio, "sleep", no_sleep)
    busy = status_error(503, "This model is currently experiencing high demand")
    first, second = FakeModel("key1", busy), FakeModel("key2", busy)
    pool = KeyPool(2)
    failover = FailoverModel([first, second], pool)

    with pytest.raises(openai.APIStatusError):
        await failover.get_response(*call_args())
    assert len(first.settings) == 2 and len(second.settings) == 2  # two passes over both keys
    assert pauses == [manager_model.BUSY_RETRY_SECONDS]
    assert pool.order() == [0, 1]  # a busy model is not the key's fault: nothing rested

    second.error = None
    assert await failover.get_response(*call_args()) == "answer from key2"
