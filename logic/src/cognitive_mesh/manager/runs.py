"""The Manager's plans as signed workflow runs: submit one card, then report the outcome.

    submit   PlanDraft -> one WorkflowRun (every step behind gate 0), linked to the task and chat
    sync     keeps each Manager task in line with its run, and posts the result to the chat once

The workflow engine (workflows/engine) approves, signs, executes once and recovers. Nothing here
runs an action.
"""

import uuid
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from cognitive_mesh.db import Database
from cognitive_mesh.db.base import utcnow
from cognitive_mesh.integrations.actions import STOPPED_EARLY
from cognitive_mesh.manager.plan import PLAYBOOK, PlanDraft
from cognitive_mesh.manager.state import load_state, save_state
from cognitive_mesh.models import (
    Chat,
    MessageRole,
    Task,
    TaskStatus,
    WorkflowRun,
    WorkflowRunStatus,
    WorkflowStep,
    WorkflowStepStatus,
)
from cognitive_mesh.security.approval_signing import ApprovalSigner
from cognitive_mesh.services import audit
from cognitive_mesh.services.chats import add_message
from cognitive_mesh.services.errors import ConflictError
from cognitive_mesh.services.tasks import transition
from cognitive_mesh.workflows.engine import ledger

OPEN_RUN_STATUSES = (
    WorkflowRunStatus.AWAITING_APPROVAL,
    WorkflowRunStatus.EXECUTING,
    WorkflowRunStatus.WAITING,
)
_WAITING_TASK = (TaskStatus.AWAITING_APPROVAL, TaskStatus.APPROVED, TaskStatus.EXECUTING)
_TASK_OUTCOME = {
    WorkflowRunStatus.COMPLETED: TaskStatus.COMPLETED,
    WorkflowRunStatus.PARTIALLY_COMPLETED: TaskStatus.COMPLETED,
    WorkflowRunStatus.NEEDS_CHECK: TaskStatus.FAILED,
    WorkflowRunStatus.FAILED: TaskStatus.FAILED,
    WorkflowRunStatus.INVALIDATED: TaskStatus.FAILED,
    WorkflowRunStatus.REJECTED: TaskStatus.REJECTED,
    WorkflowRunStatus.CANCELLED: TaskStatus.CANCELLED,
}
_HEADLINE = {
    WorkflowRunStatus.COMPLETED: "Done. Everything you approved has been completed:",
    WorkflowRunStatus.PARTIALLY_COMPLETED: "Some of the approved changes worked and some didn't:",
    WorkflowRunStatus.NEEDS_CHECK: (
        "I couldn't confirm every change. Please check before trying again, so nothing is "
        "done twice:"
    ),
    WorkflowRunStatus.FAILED: "The approved changes didn't go through:",
    WorkflowRunStatus.INVALIDATED: (
        "I stopped before making any change, because an account or the plan changed after it "
        "was prepared. Send the request again."
    ),
    WorkflowRunStatus.REJECTED: "Okay, you rejected the plan. Nothing was changed.",
    WorkflowRunStatus.CANCELLED: "The plan was cancelled. Nothing more will be changed.",
}
_STEP_MARK = {
    WorkflowStepStatus.SUCCEEDED: "Done",
    WorkflowStepStatus.FAILED: "Failed",
    WorkflowStepStatus.NEEDS_CHECK: "Check this",
    WorkflowStepStatus.SKIPPED: "Not done",
}
_ITEMIZED = {
    WorkflowRunStatus.COMPLETED,
    WorkflowRunStatus.PARTIALLY_COMPLETED,
    WorkflowRunStatus.NEEDS_CHECK,
    WorkflowRunStatus.FAILED,
}


def plan_title(plan: PlanDraft) -> str:
    return "; ".join(step.summary for step in plan.steps)[:200] or "Proposed changes"


async def submit(
    db: Database, signer: ApprovalSigner, task: Task, plan: PlanDraft
) -> uuid.UUID:
    """One signed run for the whole plan. Raises ConflictError if an app is not connected."""
    workflow_plan = plan.to_workflow_plan(plan_title(plan))
    async with db.sessionmaker() as s:
        run = await ledger.create_run(
            s, signer,
            workspace_id=task.workspace_id,
            created_by=task.created_by,
            plan=workflow_plan,
            chat_id=task.chat_id,
            task_id=task.id,
        )
        return run.id


async def run_is_open(db: Database, run_id: uuid.UUID) -> bool:
    async with db.sessionmaker() as s:
        status = await s.scalar(select(WorkflowRun.status).where(WorkflowRun.id == run_id))
    return status in OPEN_RUN_STATUSES


def _summaries(task: Task) -> dict[str, str]:
    route: dict[str, Any] = task.resolved_route or {}
    return {step["key"]: step["summary"] for step in route.get("plan") or []}


def result_message(run: WorkflowRun, steps: list[WorkflowStep], task: Task) -> str:
    status = WorkflowRunStatus(run.status)
    lines = [_HEADLINE[status]]
    if status in _ITEMIZED:
        summaries = _summaries(task)
        for step in steps:
            mark = _STEP_MARK.get(WorkflowStepStatus(step.status), str(step.status))
            line = f"- {mark}: {summaries.get(step.key, step.action_type or step.key)}"
            if step.external_url:
                line += f" ({step.external_url})"
            if step.error and step.error.startswith(STOPPED_EARLY):
                line += f". {step.error.removeprefix(STOPPED_EARLY)}"
            lines.append(line)
    return "\n".join(lines)


async def _forget_approved_tasks(session: AsyncSession, task: Task) -> None:
    """Open tasks that were waiting for this approval are settled now."""
    state = await load_state(session, task.workspace_id, task.chat_id)
    remaining = [t for t in state.open_tasks if t.status != "waiting_for_approval"]
    if len(remaining) != len(state.open_tasks):
        settled = state.model_copy(update={"open_tasks": remaining})  # drafts are kept
        await save_state(session, task.workspace_id, task.chat_id, settled)


async def _report(session: AsyncSession, run: WorkflowRun, task: Task) -> bool:
    claimed = await session.execute(
        update(WorkflowRun)
        .where(WorkflowRun.id == run.id, WorkflowRun.reported_at.is_(None))
        .values(reported_at=utcnow())
    )
    if claimed.rowcount != 1:
        await session.rollback()
        return False
    steps = await ledger.load_steps(session, run.id)
    outcome = _TASK_OUTCOME.get(WorkflowRunStatus(run.status), TaskStatus.FAILED)
    try:
        await transition(session, task, allowed_from=_WAITING_TASK, to=outcome)
    except ConflictError:
        pass  # the user already cancelled the task; the run's outcome is still reported
    chat = await session.get(Chat, task.chat_id)
    if chat is not None:
        add_message(
            session, chat, role=MessageRole.ASSISTANT,
            content=result_message(run, steps, task), task_id=task.id,
        )
    await _forget_approved_tasks(session, task)
    audit.record(
        session, workspace_id=task.workspace_id, event="manager.plan_reported", actor="manager",
        task_id=task.id, execution_id=task.current_execution_id,
        detail={"run_id": str(run.id), "status": str(run.status)},
    )
    await session.commit()
    return True


async def sync(db: Database) -> bool:
    """Move Manager tasks with their runs. Returns True if anything changed."""
    changed = False
    async with db.sessionmaker() as s:
        pairs = list(
            (
                await s.execute(
                    select(WorkflowRun, Task)
                    .join(Task, Task.id == WorkflowRun.task_id)
                    .where(WorkflowRun.playbook == PLAYBOOK, WorkflowRun.reported_at.is_(None))
                    .execution_options(populate_existing=True)
                )
            ).all()
        )
    for run, task in pairs:
        async with db.sessionmaker() as s:
            if run.status in OPEN_RUN_STATUSES:
                if task.status == TaskStatus.CANCELLED:  # the task card's Cancel stops the run
                    closed = await ledger.close_run(
                        s, run, WorkflowRunStatus.CANCELLED, allowed_from=OPEN_RUN_STATUSES,
                        actor="user", reason="Task cancelled",
                    )
                    fresh = await s.get(WorkflowRun, run.id, populate_existing=True)
                    if closed and fresh is not None:
                        await _report(s, fresh, task)
                        changed = True
                elif run.status != WorkflowRunStatus.AWAITING_APPROVAL and (
                    task.status == TaskStatus.AWAITING_APPROVAL
                ):
                    await transition(
                        s, task, allowed_from=[TaskStatus.AWAITING_APPROVAL],
                        to=TaskStatus.EXECUTING,
                    )
                    await s.commit()
                    changed = True
                continue
            changed = await _report(s, run, task) or changed
    return changed
