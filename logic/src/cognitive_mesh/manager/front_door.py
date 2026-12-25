"""The graph's entry point for the Agents SDK Manager.

    stored turn      recovery replays the stored reply (and its still-open run): no model call
    cancel word      with open tasks, drops them in code; stopping never depends on a model
    team turn        the Manager understands the message and hands it through specialists
                     (Writer -> Publisher, Inbox -> Sheets, ...); open tasks, drafts and the
                     last agent are saved for the chat
    plan             proposed changes become ONE signed workflow run, shown as one card
    unavailable      returns None, and the caller uses the legacy router for this message
"""

import logging
import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, update

from cognitive_mesh.db import Database
from cognitive_mesh.integrations.gateway import IntegrationGateway
from cognitive_mesh.manager import history, runs
from cognitive_mesh.manager.agent import PROMPT_VERSION
from cognitive_mesh.manager.context import ManagerContext, ReadRecord
from cognitive_mesh.manager.plan import PlanDraft
from cognitive_mesh.manager.progress import ProgressSink
from cognitive_mesh.manager.service import ManagerOutcome, ManagerService, ManagerUnavailableError
from cognitive_mesh.manager.state import ManagerState, load_state, save_state
from cognitive_mesh.models import ConnectionStatus, IntegrationConnection, MessageRole, Task
from cognitive_mesh.security.approval_signing import ApprovalSigner
from cognitive_mesh.services import uploads
from cognitive_mesh.services.active_items import load_active_items
from cognitive_mesh.services.conversation import CANCEL_WORDS, CANCELLED_REPLY
from cognitive_mesh.services.errors import DomainError
from cognitive_mesh.services.long_term_memory import LongTermMemory

logger = logging.getLogger(__name__)

ENGINE = "agents"
NO_SIGNER = (
    "I prepared the changes, but approvals aren't configured on this server, so nothing was "
    "changed."
)

# The legacy router can't use files, so it must never answer for them (it could post without the
# picture the user added).
FILES_NOT_USED = (
    "I couldn't reach the AI model just now, so I did nothing with your file. Please send your "
    "message again in a moment, with the file."
)
# Only the agent team can make ads. If it can't run, say so instead of letting the legacy router
# list what it can do, which reads as "there is no ads agent".
ADS_NOT_AVAILABLE = (
    "I couldn't reach the AI model just now, so I didn't start your ad and nothing was changed. "
    "Please try again in a moment."
)
_ADS_REQUEST = re.compile(
    r"\b(ads?|advert\w*|campaigns?|boost\w*|sponsor\w*)\b"
    r"|\b(an|the|my|this|run|facebook|instagram)\s+adds?\b",  # "run an add" is a common typo
    re.IGNORECASE,
)


def is_ads_request(text: str) -> bool:
    return bool(_ADS_REQUEST.search(text))


@dataclass(frozen=True)
class FrontDoorResult:
    reply: str
    run_id: uuid.UUID | None = None  # the plan's workflow run, waiting for the user's approval
    reads: tuple[ReadRecord, ...] = ()
    model_calls: int = 0
    replayed: bool = False


def is_manager_route(data: dict[str, Any] | None) -> bool:
    return bool(data) and data.get("engine") == ENGINE  # type: ignore[union-attr]


def is_cancel(text: str) -> bool:
    return text.strip().lower().rstrip(".!") in CANCEL_WORDS


def _stored(
    command: str, outcome: ManagerOutcome | None, reply: str, run_id: uuid.UUID | None = None
) -> dict[str, Any]:
    return {
        "engine": ENGINE,
        "routed_by": ENGINE,
        "prompt_version": PROMPT_VERSION,
        "command": command,
        "reply": reply,
        "open_tasks": [t.model_dump() for t in outcome.state.open_tasks] if outcome else [],
        "reads": [
            {"tool": r.tool, "app": r.app, "ok": r.ok, "note": r.note}
            for r in (outcome.reads if outcome else ())
        ],
        "plan": [step.to_dict() for step in outcome.plan.steps] if outcome else [],
        "model_calls": outcome.model_calls if outcome else 0,
        "team": [
            {"from": h.source, "to": h.target, "intent": h.brief.intent,
             "part": h.brief.your_part}
            for h in (outcome.handoffs if outcome else ())
        ],
        "answered_by": outcome.last_agent if outcome else "",
        "run_id": str(run_id) if run_id else None,
    }


async def _connected(session: Any, workspace_id: uuid.UUID) -> frozenset[str]:
    rows = await session.scalars(
        select(IntegrationConnection.toolkit_slug).where(
            IntegrationConnection.workspace_id == workspace_id,
            IntegrationConnection.status == ConnectionStatus.ACTIVE,
        )
    )
    return frozenset(rows)


async def has_files(db: Database, task: Task) -> bool:
    async with db.sessionmaker() as s:
        return bool(await uploads.for_tasks(s, task.workspace_id, [task.id]))


async def _finish(
    db: Database, task: Task, state: ManagerState, route: dict[str, Any]
) -> None:
    async with db.sessionmaker() as s:
        await save_state(s, task.workspace_id, task.chat_id, state)
        await s.execute(update(Task).where(Task.id == task.id).values(resolved_route=route))
        await s.commit()


async def handle(
    task: Task,
    *,
    db: Database,
    gateway: IntegrationGateway,
    memory: LongTermMemory,
    service: ManagerService | None,
    signer: ApprovalSigner | None = None,
    progress: ProgressSink | None = None,
) -> FrontDoorResult | None:
    """The Manager's answer to this task, or None to use the legacy router."""
    if is_manager_route(task.resolved_route):
        stored = task.resolved_route or {}
        run_id = uuid.UUID(stored["run_id"]) if stored.get("run_id") else None
        # A run that was already decided belongs to the earlier attempt: a retry starts fresh.
        if run_id is None or await runs.run_is_open(db, run_id):
            return FrontDoorResult(
                reply=str(stored.get("reply") or ""), run_id=run_id, replayed=True
            )

    async with db.sessionmaker() as s:
        state = await load_state(s, task.workspace_id, task.chat_id)
        if state.open_tasks and is_cancel(task.request):
            await s.commit()
            await _finish(db, task, ManagerState(), _stored(task.request, None, CANCELLED_REPLY))
            return FrontDoorResult(reply=CANCELLED_REPLY)
        attached = (await uploads.for_tasks(s, task.workspace_id, [task.id])).get(task.id, [])
        if service is None:
            return FrontDoorResult(reply=FILES_NOT_USED) if attached else None
        connected = await _connected(s, task.workspace_id)
        active = await load_active_items(s, task.workspace_id, task.chat_id)
        earlier = await history.recent_messages(s, task.chat_id, task.id)
        files = await uploads.for_tasks(s, task.workspace_id, [m.task_id for m in earlier])
        summary = await history.chat_summary(s, task.chat_id)
        await s.commit()  # never hold a database transaction open during a model call

    facts = await memory.relevant_facts(task.workspace_id, task.request)
    contacts = await memory.contacts(task.workspace_id)
    context = ManagerContext(
        workspace_id=task.workspace_id,
        chat_id=task.chat_id,
        task_id=task.id,
        user_id=str(task.created_by),
        request=task.request,
        db=db,
        gateway=gateway,
        memory=memory,
        connected=connected,
        active=active,
        state=state,
        briefing=history.briefing(
            summary=summary, facts=facts, active=active.describe(), open_tasks=state.describe()
        ),
        progress=progress,
    )
    context.provenance.add("user", "this message", task.request)
    for message in earlier:
        if message.role == MessageRole.USER:
            context.provenance.add("user", "earlier message", message.content)
    for upload in (*attached, *(f for group in files.values() for f in group)):
        context.provenance.add("user", "attached file", uploads.reference(upload))
    for fact in facts:
        context.provenance.add("memory", "saved fact", fact)
    for name, address in contacts.items():
        context.provenance.add("memory", "saved contact", f"{name} {address}")
    for draft in state.drafts:
        context.provenance.add("draft", f"{draft.platform} draft", draft.text)

    try:
        outcome = await service.run(
            context, history.as_input(earlier, task.request, files, attached)
        )
    except ManagerUnavailableError:
        if attached:
            logger.warning("Manager agent unavailable for a message with files", exc_info=True)
            return FrontDoorResult(reply=FILES_NOT_USED)
        if is_ads_request(task.request):
            logger.warning("Manager agent unavailable for an ads request", exc_info=True)
            return FrontDoorResult(reply=ADS_NOT_AVAILABLE)
        logger.warning("Manager agent unavailable; using the legacy router", exc_info=True)
        return None

    reply, run_id = await _submit_plan(db, signer, task, outcome.plan, outcome.reply)
    await _finish(db, task, outcome.state, _stored(task.request, outcome, reply, run_id))
    return FrontDoorResult(
        reply=reply, run_id=run_id, reads=outcome.reads, model_calls=outcome.model_calls
    )


async def _submit_plan(
    db: Database, signer: ApprovalSigner | None, task: Task, plan: PlanDraft, reply: str
) -> tuple[str, uuid.UUID | None]:
    """(reply, run id). A plan that can't be submitted is reported, and nothing changes."""
    if plan.is_empty:
        return reply, None
    if signer is None:
        return NO_SIGNER, None
    try:
        return reply, await runs.submit(db, signer, task, plan)
    except (DomainError, ValueError) as exc:
        detail = getattr(exc, "detail", None) or str(exc)
        logger.warning("Manager plan was not submitted: %s", detail)
        return f"I couldn't prepare that for approval ({detail}). Nothing was changed.", None
