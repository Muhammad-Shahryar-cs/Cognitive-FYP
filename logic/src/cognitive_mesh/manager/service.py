"""One Manager turn: context in, ManagerOutcome out. Raises ManagerUnavailableError on any
model failure, so the caller can fall back to the legacy router."""

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from agents import FunctionTool, Model, Runner, set_tracing_disabled

from cognitive_mesh.config import Settings
from cognitive_mesh.manager.agent import build_manager_agent
from cognitive_mesh.manager.context import ManagerContext, ReadRecord
from cognitive_mesh.manager.model import build_manager_model
from cognitive_mesh.manager.plan import PlanDraft
from cognitive_mesh.manager.state import ManagerState
from cognitive_mesh.manager.tools import MANAGER_TOOLS
from cognitive_mesh.services.errors import ConfigurationError

logger = logging.getLogger(__name__)
set_tracing_disabled(True)  # traces would be sent to OpenAI; this app has no OpenAI account

DEFAULT_MAX_TURNS = 6
DEFAULT_TIMEOUT_SECONDS = 90.0


class ManagerUnavailableError(Exception):
    """The model could not finish this turn. Nothing was changed."""


@dataclass(frozen=True)
class ManagerOutcome:
    reply: str
    state: ManagerState  # open tasks to keep for the next message
    plan: PlanDraft  # proposed changes for one approval card; empty in Phase 1
    reads: tuple[ReadRecord, ...]
    model_calls: int


class ManagerService:
    def __init__(
        self,
        model: Model,
        *,
        tools: Sequence[FunctionTool] = MANAGER_TOOLS,
        max_turns: int = DEFAULT_MAX_TURNS,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._agent = build_manager_agent(model, tools)
        self._max_turns = max_turns
        self._timeout = timeout_seconds

    async def run(
        self, context: ManagerContext, conversation: list[dict[str, Any]]
    ) -> ManagerOutcome:
        try:
            result = await asyncio.wait_for(
                Runner.run(
                    self._agent, conversation, context=context, max_turns=self._max_turns
                ),
                self._timeout,
            )
        except Exception as exc:
            raise ManagerUnavailableError(f"{type(exc).__name__}: {exc}") from exc
        if context.reply is not None:
            reply, open_tasks = context.reply.message, list(context.reply.open_tasks)
        else:  # ended with plain text instead of reply_to_user: keep earlier open tasks
            reply = str(result.final_output or "").strip()
            open_tasks = list(context.state.open_tasks)
        if not reply:
            raise ManagerUnavailableError("The Manager returned no reply")
        return ManagerOutcome(
            reply=reply,
            state=ManagerState(open_tasks=open_tasks),
            plan=context.plan,
            reads=tuple(context.reads),
            model_calls=len(result.raw_responses),
        )


def default_manager_factory(settings: Settings) -> ManagerService | None:
    """The Manager when MANAGER_ENGINE=agents and a key is configured, otherwise None."""
    if settings.manager_engine != "agents":
        return None
    try:
        model = build_manager_model(settings)
    except ConfigurationError:
        logger.warning("MANAGER_ENGINE=agents but no Gemini key is set; using the legacy router")
        return None
    return ManagerService(
        model,
        max_turns=settings.manager_max_turns,
        timeout_seconds=settings.manager_timeout_seconds,
    )
