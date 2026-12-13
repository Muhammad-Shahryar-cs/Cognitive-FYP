"""The Home page summary: what the team did, built from the database only.

Every action that runs leaves one Publication row (a post, an email, a contact,
an event...). So published rows are the record of finished work, and the
approval behind each row holds what was sent.
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from cognitive_mesh.manager.progress import STEP_EVENT
from cognitive_mesh.models import Approval, ApprovalStatus, AuditEvent, Publication
from cognitive_mesh.models.publication import PublicationStatus
from cognitive_mesh.models.work import Task, TaskStatus
from cognitive_mesh.services.accounts import Account

DAYS = 14
MAX_POSTS = 6
MAX_WORKING = 3
MAX_TEXT = 280

AREAS = ("social", "email", "crm", "calendar", "sheets", "notion")
_AREA_BY_TOOLKIT = {
    "linkedin": "social",
    "facebook": "social",
    "instagram": "social",
    "gmail": "email",
    "hubspot": "crm",
    "salesforce": "crm",
    "zoho": "crm",
    "googlecalendar": "calendar",
    "googlesheets": "sheets",
    "notion": "notion",
}
SOCIAL = frozenset(k for k, v in _AREA_BY_TOOLKIT.items() if v == "social")
WORKING = (TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.APPROVED, TaskStatus.EXECUTING)


@dataclass
class Post:
    id: uuid.UUID
    task_id: uuid.UUID
    chat_id: uuid.UUID
    platform: str
    status: str
    text: str
    image_url: str | None
    account: str | None
    external_url: str | None
    created_at: datetime


@dataclass
class AgentStat:
    agent: str
    jobs: int
    last_active: datetime


@dataclass
class WorkingTask:
    task_id: uuid.UUID
    chat_id: uuid.UUID
    request: str
    agent: str | None
    step: str | None
    started_at: datetime


@dataclass
class Summary:
    posts_published: int
    actions_done: int
    tasks_done: int
    waiting: int
    days: list[dict[str, Any]] = field(default_factory=list)
    posts: list[Post] = field(default_factory=list)
    team: list[AgentStat] = field(default_factory=list)
    working: list[WorkingTask] = field(default_factory=list)


def area_of(toolkit: str) -> str | None:
    return _AREA_BY_TOOLKIT.get(toolkit)


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_TEXT else f"{text[: MAX_TEXT - 1]}…"


def post_text(payload: dict[str, Any]) -> str:
    """LinkedIn calls it commentary, Facebook message, Instagram caption."""
    for key in ("commentary", "message", "caption", "text"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return _clip(value)
    return ""


def post_image(payload: dict[str, Any]) -> str | None:
    image = payload.get("image")
    url = image.get("url") if isinstance(image, dict) else None
    return url if isinstance(url, str) and url.startswith("https://") else None


def post_account(payload: dict[str, Any]) -> str | None:
    page, account = payload.get("page"), payload.get("account")
    if isinstance(page, dict) and page.get("name"):
        return str(page["name"])
    if isinstance(account, dict) and account.get("username"):
        return f"@{account['username']}"
    return None


def day_series(rows: list[tuple[str, datetime]], today: date, days: int = DAYS) -> list[dict[str, Any]]:
    """One entry per day, oldest first, with a count for every area."""
    first = today - timedelta(days=days - 1)
    series = {first + timedelta(days=i): dict.fromkeys(AREAS, 0) for i in range(days)}
    for toolkit, at in rows:
        area, day = area_of(toolkit), _as_utc(at).date()
        if area and day in series:
            series[day][area] += 1
    return [{"date": d.isoformat(), **counts} for d, counts in series.items()]


async def summary(session: AsyncSession, account: Account, now: datetime | None = None) -> Summary:
    ws = account.workspace.id
    now = _as_utc(now or datetime.now(UTC))
    since = now - timedelta(days=DAYS)
    published = (Publication.workspace_id == ws, Publication.status == PublicationStatus.PUBLISHED)

    actions_done = await session.scalar(select(func.count()).where(*published)) or 0
    posts_published = (
        await session.scalar(
            select(func.count()).where(*published, Publication.toolkit_slug.in_(SOCIAL))
        )
        or 0
    )
    tasks_done = (
        await session.scalar(
            select(func.count()).where(Task.workspace_id == ws, Task.status == TaskStatus.COMPLETED)
        )
        or 0
    )
    waiting = (
        await session.scalar(
            select(func.count()).where(
                Approval.workspace_id == ws, Approval.status == ApprovalStatus.PENDING
            )
        )
        or 0
    )

    recent = await session.execute(
        select(Publication.toolkit_slug, Publication.created_at).where(
            *published, Publication.created_at >= since
        )
    )
    days = day_series([(t, at) for t, at in recent.all()], now.date())

    post_rows = await session.execute(
        select(Publication, Approval.payload, Task.chat_id)
        .join(Approval, Approval.id == Publication.approval_id)
        .join(Task, Task.id == Publication.task_id)
        .where(
            Publication.workspace_id == ws,
            Publication.toolkit_slug.in_(SOCIAL),
            Publication.status != PublicationStatus.SENDING,
        )
        .order_by(Publication.created_at.desc())
        .limit(MAX_POSTS)
    )
    posts = [
        Post(
            id=pub.id,
            task_id=pub.task_id,
            chat_id=chat_id,
            platform=pub.toolkit_slug,
            status=pub.status,
            text=post_text(payload or {}),
            image_url=post_image(payload or {}),
            account=post_account(payload or {}),
            external_url=pub.external_url if pub.status == PublicationStatus.PUBLISHED else None,
            created_at=pub.created_at,
        )
        for pub, payload, chat_id in post_rows.all()
    ]

    team_rows = await session.execute(
        select(AuditEvent.detail, AuditEvent.task_id, AuditEvent.created_at).where(
            AuditEvent.workspace_id == ws, AuditEvent.event == STEP_EVENT
        )
    )
    jobs: dict[str, set[uuid.UUID]] = {}
    last: dict[str, datetime] = {}
    for detail, task_id, at in team_rows.all():
        agent = (detail or {}).get("agent")
        if not agent or task_id is None:
            continue
        jobs.setdefault(agent, set()).add(task_id)
        last[agent] = max(last.get(agent, at), at)
    team = sorted(
        (AgentStat(agent=a, jobs=len(t), last_active=last[a]) for a, t in jobs.items()),
        key=lambda s: s.last_active,
        reverse=True,
    )

    working_tasks = list(
        await session.scalars(
            select(Task)
            .where(Task.workspace_id == ws, Task.status.in_(WORKING))
            .order_by(Task.updated_at.desc())
            .limit(MAX_WORKING)
        )
    )
    working = []
    for task in working_tasks:
        step = await session.scalar(
            select(AuditEvent.detail)
            .where(AuditEvent.task_id == task.id, AuditEvent.event == STEP_EVENT)
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(1)
        )
        working.append(
            WorkingTask(
                task_id=task.id,
                chat_id=task.chat_id,
                request=_clip(task.request),
                agent=(step or {}).get("agent"),
                step=(step or {}).get("text"),
                started_at=task.created_at,
            )
        )

    return Summary(
        posts_published=posts_published,
        actions_done=actions_done,
        tasks_done=tasks_done,
        waiting=waiting,
        days=days,
        posts=posts,
        team=team,
        working=working,
    )
