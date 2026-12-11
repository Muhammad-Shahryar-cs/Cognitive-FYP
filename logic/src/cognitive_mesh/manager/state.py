"""What the agent team carries from one message to the next in a chat.

    open tasks   so "yes", "the 24th" or "do the second one" make sense
    drafts       post text the Writer saved, so "post it" next message publishes the same words
    last agent   which specialist answered last, so the Manager sends follow-ups back to it

Stored in `chat_memories.manager_state`. Only the team's own words live here: never tool output
or email text.
"""

import uuid
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cognitive_mesh.models import ChatMemory

MAX_OPEN_TASKS = 10
MAX_DRAFTS = 3
MAX_DRAFT_CHARS = 3000  # LinkedIn's limit; Facebook and Instagram allow more
OpenStatus = Literal["needs_input", "waiting_on_task", "waiting_for_approval", "not_possible_yet"]


class OpenTask(BaseModel):
    """One part of the user's request that is not finished."""

    id: str = Field(
        max_length=40,
        description="A short stable id such as 'sheet_row'. Keep the same id across turns.",
    )
    summary: str = Field(max_length=300, description="What the user wants done, in plain words.")
    status: OpenStatus = Field(
        description="needs_input: waiting for the user's answer; waiting_on_task: needs another "
        "open task first; waiting_for_approval: proposed and shown for approval; "
        "not_possible_yet: no tool can do it now."
    )
    question: str = Field(
        max_length=240,
        description="For needs_input: the exact question you asked the user. Otherwise empty.",
    )


class Draft(BaseModel):
    """Post text the Writer saved. Publishing it still needs the user's approval."""

    platform: str = Field(max_length=20)
    text: str = Field(max_length=MAX_DRAFT_CHARS)


class ManagerState(BaseModel):
    open_tasks: list[OpenTask] = Field(default_factory=list, max_length=MAX_OPEN_TASKS)
    drafts: list[Draft] = Field(default_factory=list, max_length=MAX_DRAFTS)
    last_agent: str = Field(default="", max_length=40)

    @property
    def is_empty(self) -> bool:
        return not (self.open_tasks or self.drafts or self.last_agent)

    def with_drafts(self, drafts: list[Draft]) -> "ManagerState":
        """This state plus new drafts; only the latest MAX_DRAFTS are kept."""
        return self.model_copy(update={"drafts": [*self.drafts, *drafts][-MAX_DRAFTS:]})

    def describe(self) -> str:
        sections = []
        if self.last_agent:
            sections.append(f"The last reply in this chat came from: {self.last_agent}.")
        if self.open_tasks:
            lines = []
            for task in self.open_tasks:
                line = f"- [{task.id}] {task.summary} ({task.status})"
                if task.question:
                    line += f". You asked: {task.question}"
                lines.append(line)
            sections.append("Open tasks from earlier in this chat:\n" + "\n".join(lines))
        if self.drafts:
            lines = [f"- {d.platform}: {d.text[:120]}" for d in self.drafts]
            sections.append(
                "Post drafts the Writer saved in this chat (newest last):\n" + "\n".join(lines)
            )
        return "\n\n".join(sections)


async def _row(session: AsyncSession, workspace_id: uuid.UUID, chat_id: uuid.UUID) -> ChatMemory:
    row = await session.scalar(
        select(ChatMemory)
        .where(ChatMemory.chat_id == chat_id)
        .execution_options(populate_existing=True)
    )
    if row is None:
        row = ChatMemory(workspace_id=workspace_id, chat_id=chat_id, pending=None)
        session.add(row)
        await session.flush()
    return row


async def load_state(
    session: AsyncSession, workspace_id: uuid.UUID, chat_id: uuid.UUID
) -> ManagerState:
    row = await _row(session, workspace_id, chat_id)
    try:
        return ManagerState.model_validate(row.manager_state or {})
    except ValueError:
        return ManagerState()  # an unreadable old shape is dropped rather than trusted


async def save_state(
    session: AsyncSession, workspace_id: uuid.UUID, chat_id: uuid.UUID, state: ManagerState
) -> None:
    row = await _row(session, workspace_id, chat_id)
    row.manager_state = None if state.is_empty else state.model_dump()
