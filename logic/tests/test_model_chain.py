"""LangChain employees: Bedrock first, then Gemini, per role. All offline."""

from typing import Any

import openai
import pytest
from langchain.agents.middleware import ModelCallLimitMiddleware
from langchain_core.exceptions import OutputParserException
from langchain_core.runnables import RunnableLambda
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from cognitive_mesh.agents.employees import ResearchEmployee
from cognitive_mesh.agents.llm import FailoverChatModel, is_transient
from cognitive_mesh.agents.model_chain import (
    BEDROCK_PROVIDER_LABEL,
    ModelChain,
    ModelOption,
    ProviderFallbackMiddleware,
    build_model_chain,
    structured,
    track_model_usage,
)
from cognitive_mesh.agents.providers import BEDROCK, GEMINI, ProviderHealth
from cognitive_mesh.services.errors import ConfigurationError
from cognitive_mesh.services.runner import _user_facing_error, default_pipeline_factory
from tests.test_model_providers import BLOCKED, Clock, make_settings, status_error


class Answer(BaseModel):
    text: str


class FakeModel:
    """Stands in for a chat model: records the structured-output method and each call."""

    def __init__(self, name: str, result: Any = None, error: BaseException | None = None) -> None:
        self.name, self.result, self.error = name, result, error
        self.methods: list[str] = []
        self.calls = 0

    def with_structured_output(self, schema: type, method: str) -> RunnableLambda:
        self.methods.append(method)
        return RunnableLambda(self._run)

    def _run(self, _: Any) -> Any:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.result


def make_chain(*models: tuple[str, FakeModel], clock: Clock | None = None) -> ModelChain:
    health = ProviderHealth(clock=clock or Clock())
    options = [ModelOption(provider, m.name, m) for provider, m in models]  # type: ignore[arg-type]
    return ModelChain("writer", options, health)


ANSWER = Answer(text="hi")


# ---------- structured output across the chain ----------
async def test_each_provider_gets_its_own_structured_output_method() -> None:
    bedrock, gemini = FakeModel("openai.gpt-oss-120b", ANSWER), FakeModel("gemini", ANSWER)
    make_chain((BEDROCK, bedrock), (GEMINI, gemini)).structured(Answer)
    assert bedrock.methods == ["function_calling"]  # gpt-oss fences json_schema replies
    assert gemini.methods == ["json_schema"]


async def test_a_blocked_account_skips_every_bedrock_model_until_the_rest_ends() -> None:
    clock = Clock()
    primary = FakeModel("openai.gpt-oss-120b", error=BLOCKED)
    backup = FakeModel("zai.glm-4.7-flash", ANSWER)
    gemini = FakeModel("gemini", Answer(text="from gemini"))
    chain = make_chain((BEDROCK, primary), (BEDROCK, backup), (GEMINI, gemini), clock=clock)
    call = chain.structured(Answer)

    assert (await call.ainvoke("hi")).text == "from gemini"
    assert (primary.calls, backup.calls) == (1, 0)  # the backup is skipped in the same call
    await call.ainvoke("again")
    assert (primary.calls, gemini.calls) == (1, 2)  # Bedrock is resting
    clock.now += 3601
    primary.error = None
    primary.result = Answer(text="bedrock is back")
    assert (await call.ainvoke("later")).text == "bedrock is back"


async def test_a_missing_model_moves_to_the_backup_model() -> None:
    primary = FakeModel("nvidia.nemotron-super-3-120b", error=status_error(404, "not found"))
    backup = FakeModel("zai.glm-4.7-flash", Answer(text="backup"))
    chain = make_chain((BEDROCK, primary), (BEDROCK, backup))
    assert (await chain.structured(Answer).ainvoke("hi")).text == "backup"


@pytest.mark.parametrize(
    "bad", [OutputParserException("not json"), None], ids=["unparseable", "no tool call"]
)
async def test_unusable_bedrock_output_tries_the_next_model_without_resting(bad: Any) -> None:
    clock = Clock()
    primary = FakeModel("openai.gpt-oss-120b", None, bad if isinstance(bad, Exception) else None)
    gemini = FakeModel("gemini", Answer(text="gemini"))
    chain = make_chain((BEDROCK, primary), (GEMINI, gemini), clock=clock)
    assert (await chain.structured(Answer).ainvoke("hi")).text == "gemini"
    assert chain.ready()[0].name == "openai.gpt-oss-120b"  # not rested: next call tries it again


async def test_our_own_bug_is_raised_not_hidden() -> None:
    primary = FakeModel("openai.gpt-oss-120b", error=ValueError("bug"))
    chain = make_chain((BEDROCK, primary), (GEMINI, FakeModel("gemini", ANSWER)))
    with pytest.raises(ValueError, match="bug"):
        await chain.structured(Answer).ainvoke("hi")


async def test_the_last_model_raises_its_own_error() -> None:
    only = FakeModel("openai.gpt-oss-120b", error=BLOCKED)
    with pytest.raises(openai.APIStatusError):
        await make_chain((BEDROCK, only)).structured(Answer).ainvoke("hi")


async def test_drafts_record_the_model_that_answered() -> None:
    primary = FakeModel("openai.gpt-oss-120b", error=BLOCKED)
    gemini = FakeModel("gemini-4-hydrogen", ANSWER)
    chain = make_chain((BEDROCK, primary), (GEMINI, gemini))
    with track_model_usage() as usage:
        await chain.structured(Answer).ainvoke("hi")
    assert usage.answered_by("writer") == ("gemini-4-hydrogen", "google_genai")
    assert usage.answered_by("email") is None

    bedrock = make_chain((BEDROCK, FakeModel("openai.gpt-oss-120b", ANSWER)))
    with track_model_usage() as usage:
        await bedrock.structured(Answer).ainvoke("hi")
    assert usage.answered_by("writer") == ("openai.gpt-oss-120b", BEDROCK_PROVIDER_LABEL)


def test_a_plain_model_keeps_json_schema() -> None:
    model = FakeModel("gemini", ANSWER)
    structured(model, Answer)  # type: ignore[arg-type]
    assert model.methods == ["json_schema"]


# ---------- Deep Agent model calls ----------
class FakeRequest:
    def __init__(self, model: Any = None) -> None:
        self.model = model

    def override(self, *, model: Any) -> "FakeRequest":
        return FakeRequest(model)


async def test_agent_model_calls_fall_back_to_gemini() -> None:
    primary = FakeModel("openai.gpt-oss-120b")
    gemini = FakeModel("gemini")
    middleware = ProviderFallbackMiddleware(make_chain((BEDROCK, primary), (GEMINI, gemini)))
    tried: list[str] = []

    async def handler(request: FakeRequest) -> str:
        tried.append(request.model.name)
        if request.model is primary:
            raise BLOCKED
        return f"answer from {request.model.name}"

    assert await middleware.awrap_model_call(FakeRequest(), handler) == "answer from gemini"  # type: ignore[arg-type]
    assert await middleware.awrap_model_call(FakeRequest(), handler) == "answer from gemini"  # type: ignore[arg-type]
    assert tried == ["openai.gpt-oss-120b", "gemini", "gemini"]


def test_research_agent_gets_fallback_subagent_and_a_call_limit() -> None:
    chain = make_chain(
        (BEDROCK, FakeModel("nvidia.nemotron-super-3-120b")), (GEMINI, FakeModel("gemini"))
    )
    model, middleware, subagents = ResearchEmployee(chain, provider=None)._model_and_middleware()  # type: ignore[arg-type]
    assert model is chain.options[0].model
    assert any(isinstance(m, ModelCallLimitMiddleware) for m in middleware)
    assert any(isinstance(m, ProviderFallbackMiddleware) for m in middleware)
    assert subagents[0]["name"] == "general-purpose"
    assert any(isinstance(m, ProviderFallbackMiddleware) for m in subagents[0]["middleware"])


def test_research_on_gemini_alone_is_unchanged() -> None:
    chain = make_chain((GEMINI, FakeModel("gemini")))
    _model, middleware, subagents = ResearchEmployee(chain, provider=None)._model_and_middleware()  # type: ignore[arg-type]
    assert subagents == [] and len(middleware) == 1  # only the retry, as before


# ---------- building chains from settings ----------
BEDROCK_SETTINGS = {"llm_provider": "bedrock", "aws_bearer_token_bedrock": "ABSK-test"}


def names(chain: ModelChain) -> list[tuple[str, str]]:
    return [(o.provider, o.name) for o in chain.options]


def test_gemini_only_settings_give_one_gemini_model() -> None:
    chain = build_model_chain(make_settings(google_api_key="g1"), "writer")
    assert names(chain) == [(GEMINI, "gemini-4-hydrogen")]
    assert isinstance(chain.primary, FailoverChatModel)


def test_each_role_gets_its_bedrock_model_then_backup_then_gemini() -> None:
    settings = make_settings(google_api_key="g1", **BEDROCK_SETTINGS)
    gemini = (GEMINI, settings.llm_model)
    assert names(build_model_chain(settings, "research")) == [
        (BEDROCK, "nvidia.nemotron-super-3-120b"), (BEDROCK, "zai.glm-4.7-flash"), gemini,
    ]
    assert names(build_model_chain(settings, "writer"))[0] == (BEDROCK, "openai.gpt-oss-120b")
    assert names(build_model_chain(settings, "intent"))[0] == (
        BEDROCK, "nvidia.nemotron-nano-3-30b"
    )


def test_bedrock_models_use_the_mantle_route_with_tuned_settings() -> None:
    settings = make_settings(**BEDROCK_SETTINGS, aws_region="us-west-2")
    writer, backup = (o.model for o in build_model_chain(settings, "writer").options)
    assert isinstance(writer, ChatOpenAI) and isinstance(backup, ChatOpenAI)
    assert writer.openai_api_base == "https://bedrock-mantle.us-west-2.api.aws/v1"
    assert writer.use_responses_api is False and writer.max_retries == 0
    assert writer.reasoning_effort == "low" and backup.reasoning_effort is None
    assert writer.max_tokens == 4000


def test_one_model_for_two_roles_is_not_listed_twice() -> None:
    settings = make_settings(**BEDROCK_SETTINGS, bedrock_writer_model="zai.glm-4.7-flash")
    assert names(build_model_chain(settings, "writer")) == [(BEDROCK, "zai.glm-4.7-flash")]


def test_no_model_key_is_a_configuration_error() -> None:
    with pytest.raises(ConfigurationError):
        build_model_chain(make_settings(), "writer")


def test_the_pipeline_builds_offline_with_bedrock() -> None:
    settings = make_settings(google_api_key="g1", **BEDROCK_SETTINGS)
    assert default_pipeline_factory(settings, gateway=None, user_id="u") is not None  # type: ignore[arg-type]


# ---------- errors ----------
def test_bedrock_network_and_server_errors_are_transient_but_429_is_not() -> None:
    import httpx

    request = httpx.Request("POST", "https://bedrock.test/v1")
    assert is_transient(openai.APIConnectionError(request=request))
    assert is_transient(status_error(503, "busy"))
    assert not is_transient(status_error(429, "quota"))
    assert not is_transient(BLOCKED)


def test_a_blocked_account_without_backup_gets_a_clear_message() -> None:
    wrapped = RuntimeError("graph failed")
    wrapped.__cause__ = BLOCKED
    assert "Amazon Bedrock refused" in _user_facing_error(wrapped)
