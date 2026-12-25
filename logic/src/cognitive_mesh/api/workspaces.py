from decimal import Decimal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from cognitive_mesh.deps import CurrentAccountDep, OwnedWorkspaceDep, SessionDep
from cognitive_mesh.integrations import meta_ads
from cognitive_mesh.schemas import WorkspaceOut
from cognitive_mesh.services import audit

router = APIRouter(tags=["workspaces"])


class AdLimitOut(BaseModel):
    """The most active ad campaigns may spend per day. Empty until the user sets it."""

    amount: float | None
    currency: str | None


class AdLimitIn(BaseModel):
    amount: Decimal = Field(gt=0, le=1_000_000)
    currency: str = Field(pattern=r"^[A-Z]{3}$")


def _ad_limit(account: CurrentAccountDep) -> AdLimitOut:
    minor, currency = account.workspace.ads_daily_limit_minor, account.workspace.ads_limit_currency
    if minor is None or currency is None:
        return AdLimitOut(amount=None, currency=None)
    return AdLimitOut(amount=meta_ads.from_minor(minor, currency), currency=currency)


@router.get("/workspace", response_model=WorkspaceOut)
async def current_workspace(account: CurrentAccountDep) -> WorkspaceOut:
    """The caller's own workspace. No ID needed: it's derived from the token."""
    return WorkspaceOut.model_validate(account.workspace)


@router.get("/workspace/ad-limit", response_model=AdLimitOut)
async def get_ad_limit(account: CurrentAccountDep) -> AdLimitOut:
    return _ad_limit(account)


@router.put("/workspace/ad-limit", response_model=AdLimitOut)
async def set_ad_limit(
    body: AdLimitIn, account: CurrentAccountDep, session: SessionDep
) -> AdLimitOut:
    """Only the signed-in user can change the limit. No agent tool calls this."""
    try:
        minor = meta_ads.to_minor(body.amount, body.currency)
    except meta_ads.InvalidAdError as exc:
        raise HTTPException(422, str(exc)) from exc
    workspace = account.workspace
    audit.record(
        session, workspace_id=workspace.id, event="ads.daily_limit_changed", actor="user",
        actor_user_id=account.user.id,
        detail={
            "from": [workspace.ads_daily_limit_minor, workspace.ads_limit_currency],
            "to": [minor, body.currency],
        },
    )
    workspace.ads_daily_limit_minor = minor
    workspace.ads_limit_currency = body.currency
    await session.commit()
    return _ad_limit(account)


@router.get("/workspaces/{workspace_id}", response_model=WorkspaceOut)
async def get_workspace(workspace: OwnedWorkspaceDep) -> WorkspaceOut:
    """A workspace by ID, only if the caller owns it (404 otherwise).

    Future workspace-scoped routes (chats, tasks, ...) reuse OwnedWorkspaceDep.
    """
    return WorkspaceOut.model_validate(workspace)
