"""The conversation the Manager sees: recent messages from both sides, and a short briefing.

Including the assistant's own messages is what lets "yes" answer the question it asked.
"""

import uuid
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from cognitive_mesh.models import ChatMemory, Message, MessageRole, Upload
from cognitive_mesh.services import uploads

MAX_HISTORY_MESSAGES = 12
MAX_MESSAGE_CHARS = 800


def _clip(text: str, limit: int = MAX_MESSAGE_CHARS) -> str:
    return text if len(text) <= limit else f"{text[:limit]}…"


async def recent_messages(
    session: AsyncSession, chat_id: uuid.UUID, current_task_id: uuid.UUID
) -> list[Message]:
    """The latest messages before this task, oldest first."""
    rows = await session.scalars(
        select(Message)
        .where(
            Message.chat_id == chat_id,
            or_(Message.task_id.is_(None), Message.task_id != current_task_id),
        )
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(MAX_HISTORY_MESSAGES)
    )
    return list(reversed(list(rows)))


def with_files(text: str, files: list[Upload]) -> str:
    """The user's words, then one line for each file they attached."""
    return "\n".join([text, *(uploads.describe(f) for f in files)])


def as_input(
    messages: list[Message], request: str, files: dict[uuid.UUID, list[Upload]] | None = None,
    attached: list[Upload] | None = None,
) -> list[dict[str, Any]]:
    """SDK input items: earlier turns, then the current request, each with its files."""
    files = files or {}

    def sent_with(message: Message) -> list[Upload]:
        if message.role != MessageRole.USER or message.task_id is None:
            return []
        return files.get(message.task_id, [])

    items: list[dict[str, Any]] = [
        {
            "role": "user" if m.role == MessageRole.USER else "assistant",
            "content": with_files(_clip(m.content), sent_with(m)),
        }
        for m in messages
        if m.role in (MessageRole.USER, MessageRole.ASSISTANT) and m.content.strip()
    ]
    items.append({"role": "user", "content": with_files(request, attached or [])})
    return items


async def chat_summary(session: AsyncSession, chat_id: uuid.UUID) -> str:
    row = await session.scalar(select(ChatMemory).where(ChatMemory.chat_id == chat_id))
    return row.summary if row else ""


def briefing(*, summary: str, facts: list[str], active: str, open_tasks: str) -> str:
    """Background for the instructions. Never tool output or email text."""
    sections = []
    if open_tasks:
        sections.append(open_tasks)
    if active:
        sections.append(f"Items in use in this chat:\n{active}")
    if facts:
        sections.append("Saved user facts:\n" + "\n".join(f"- {f}" for f in facts))
    if summary:
        sections.append(f"Summary of earlier conversation:\n{summary}")
    return "\n\n".join(sections)
