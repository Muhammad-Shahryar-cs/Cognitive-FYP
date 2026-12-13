import uuid
from dataclasses import asdict
from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel

from cognitive_mesh.deps import CurrentAccountDep, SessionDep
from cognitive_mesh.services import dashboard as svc

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


class DayOut(BaseModel):
    date: str
    social: int
    email: int
    crm: int
    calendar: int
    sheets: int
    notion: int


class PostOut(BaseModel):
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


class AgentOut(BaseModel):
    agent: str
    jobs: int
    last_active: datetime


class WorkingOut(BaseModel):
    task_id: uuid.UUID
    chat_id: uuid.UUID
    request: str
    agent: str | None
    step: str | None
    started_at: datetime


class SummaryOut(BaseModel):
    posts_published: int
    actions_done: int
    tasks_done: int
    waiting: int
    days: list[DayOut]
    posts: list[PostOut]
    team: list[AgentOut]
    working: list[WorkingOut]


@router.get("/summary", response_model=SummaryOut)
async def get_summary(account: CurrentAccountDep, session: SessionDep) -> SummaryOut:
    """Everything the Home page shows, in one read-only call."""
    return SummaryOut.model_validate(asdict(await svc.summary(session, account)))
