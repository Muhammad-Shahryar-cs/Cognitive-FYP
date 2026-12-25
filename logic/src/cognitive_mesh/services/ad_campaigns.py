"""Meta ad campaigns: find the account, build a campaign paused, and check it before it can spend.

Uses no AI. Building runs without approval because a paused campaign spends nothing and nobody
sees it. Turning it on, changing its budget or deleting it needs the user's approval, and the
`guard_*` functions run right before each of those calls.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cognitive_mesh.db import Database
from cognitive_mesh.integrations import media, meta_ads
from cognitive_mesh.integrations.gateway import (
    ActionRejectedError,
    DraftSession,
    IntegrationGateway,
    IntegrationUnavailableError,
    ToolExecutionError,
)
from cognitive_mesh.models import Workspace

NO_LIMIT = (
    "No daily ad limit is set, so no campaign can run. The user sets it in Settings, under "
    "Ad spending; the team can't set it for them."
)
UNREACHABLE = "I couldn't reach Meta Ads. Nothing was changed. Please try again."


class AdStop(Exception):
    """Stop safely and tell the user why."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class GuardContext:
    """What a last check may use. The tenant comes from the approved run, never from a model."""

    db: Database
    gateway: IntegrationGateway
    user_id: str
    workspace_id: uuid.UUID


@dataclass(frozen=True)
class DailyLimit:
    minor: int
    currency: str

    def __str__(self) -> str:
        return meta_ads.money(self.minor, self.currency)


@dataclass(frozen=True)
class Running:
    """What the account's active campaigns may spend per day now."""

    daily_minor: int
    lifetime_campaigns: int  # these have a total budget instead of a daily one


async def _read(
    gateway: IntegrationGateway, user_id: str, tool: str, arguments: dict[str, Any]
) -> Any:
    try:
        return await gateway.execute_read_only(
            user_id=user_id, toolkit_slug=meta_ads.TOOLKIT, tool_slug=tool, arguments=arguments
        )
    except (IntegrationUnavailableError, ToolExecutionError) as exc:
        raise AdStop(UNREACHABLE) from exc


# ---------- the daily limit ----------
async def daily_limit(db: Database, workspace_id: uuid.UUID) -> DailyLimit | None:
    async with db.sessionmaker() as s:
        workspace = await s.get(Workspace, workspace_id, populate_existing=True)
        if workspace is None or not workspace.ads_daily_limit_minor:
            return None
        return DailyLimit(workspace.ads_daily_limit_minor, workspace.ads_limit_currency or "")


async def running_now(
    gateway: IntegrationGateway, user_id: str, account_id: str, *, without: str = ""
) -> Running:
    """Add up the account's active budgets, leaving out the campaign `without`."""
    data = await _read(
        gateway, user_id, meta_ads.CAMPAIGNS_TOOL,
        meta_ads.campaigns_arguments(account_id, active_only=True),
    )
    sets = await _read(
        gateway, user_id, meta_ads.AD_SETS_TOOL,
        meta_ads.ad_sets_arguments(account_id, active_only=True),
    )
    if meta_ads.has_more(data) or meta_ads.has_more(sets):
        raise AdStop(
            "This ad account has too many active campaigns for me to check against your daily "
            "limit, so I stopped."
        )
    campaigns = {
        c["id"]: c for c in meta_ads.campaigns_from(data)
        if c["effective_status"] == "ACTIVE" and c["id"] != without
    }
    total = sum(c["daily_budget"] or 0 for c in campaigns.values())
    lifetime = sum(1 for c in campaigns.values() if c["lifetime_budget"])
    for ad_set in meta_ads.ad_sets_from(sets):  # budgets can sit on the ad sets instead
        campaign = campaigns.get(ad_set["campaign_id"])
        if campaign is None or ad_set["effective_status"] != "ACTIVE":
            continue
        if not campaign["daily_budget"]:
            total += ad_set["daily_budget"] or 0
            lifetime += 1 if ad_set["lifetime_budget"] else 0
    return Running(total, lifetime)


async def check_limit(
    db: Database, gateway: IntegrationGateway, *, workspace_id: uuid.UUID, user_id: str,
    account: dict[str, Any], budget_minor: int, campaign_id: str = "",
) -> Running:
    """Raise unless this budget fits under the daily limit with everything already running."""
    limit = await daily_limit(db, workspace_id)
    if limit is None:
        raise AdStop(NO_LIMIT)
    currency = account["currency"]
    if limit.currency != currency:
        raise AdStop(
            f"Your daily ad limit is in {limit.currency} but this ad account uses {currency}. "
            "Set the limit in the account's currency in Settings."
        )
    running = await running_now(gateway, user_id, account["id"], without=campaign_id)
    if running.daily_minor + budget_minor > limit.minor:
        text = (
            f"{meta_ads.money(budget_minor, currency)} a day is over your daily ad limit of {limit}"
        )
        if running.daily_minor:
            already = meta_ads.money(running.daily_minor, currency)
            text += f", because active campaigns already use {already} a day"
        raise AdStop(f"{text}. Only you can raise the limit, in Settings.")
    return running


# ---------- accounts, Pages and campaigns ----------
def _pick(items: list[dict[str, Any]], wanted: str, what: str) -> dict[str, Any]:
    wanted = wanted.strip()
    if wanted:
        items = [i for i in items if wanted.casefold() in (i["name"].casefold(), i["id"])] or [
            i for i in items if wanted.casefold() in i["name"].casefold()
        ]
        if not items:
            raise AdStop(f"I can't find {what} called {wanted}.")
    if not items:
        raise AdStop(f"I can't see {what} you can use. Check your access in Meta Business settings.")
    if len(items) > 1:
        names = ", ".join(f"{i['name']} ({i['id']})" for i in items[:10])
        raise AdStop(f"There is more than one: {names}. Ask the user which one to use.")
    return items[0]


async def accounts(gateway: IntegrationGateway, user_id: str) -> list[dict[str, Any]]:
    data = await _read(gateway, user_id, meta_ads.ACCOUNTS_TOOL, meta_ads.accounts_arguments())
    return meta_ads.accounts_from(data)


async def pages(
    gateway: IntegrationGateway, user_id: str, account_id: str
) -> list[dict[str, str]]:
    data = await _read(
        gateway, user_id, meta_ads.PAGES_TOOL, meta_ads.pages_arguments(account_id)
    )
    return meta_ads.pages_from(data)


async def pick_account(gateway: IntegrationGateway, user_id: str, wanted: str) -> dict[str, Any]:
    usable = [a for a in await accounts(gateway, user_id) if a["usable"]]
    return _pick(usable, wanted, "an ad account")


async def pick_page(
    gateway: IntegrationGateway, user_id: str, account_id: str, wanted: str
) -> dict[str, Any]:
    return _pick(await pages(gateway, user_id, account_id), wanted, "a Facebook Page")


async def campaigns(
    gateway: IntegrationGateway, user_id: str, account_id: str
) -> list[dict[str, Any]]:
    """The account's newest campaigns."""
    data = await _read(
        gateway, user_id, meta_ads.CAMPAIGNS_TOOL, meta_ads.campaigns_arguments(account_id)
    )
    return meta_ads.campaigns_from(data)


async def pick_campaign(
    gateway: IntegrationGateway, user_id: str, wanted: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(account, campaign) for one campaign name or id, in any account the user can use."""
    if not wanted.strip():
        raise AdStop("Say which campaign, by its name.")
    owners: dict[str, dict[str, Any]] = {}
    found: list[dict[str, Any]] = []
    for account in await accounts(gateway, user_id):
        if account["usable"]:
            for campaign in await campaigns(gateway, user_id, account["id"]):
                owners[campaign["id"]] = account
                found.append(campaign)
    campaign = _pick(found, wanted, "a campaign")
    return owners[campaign["id"]], campaign


def start_time(start_date: str, timezone: str, now: datetime) -> datetime:
    """Midnight of `start_date` in the ad account's timezone, or now when it is empty or today."""
    if not start_date.strip():
        return now
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    try:
        day = datetime.strptime(start_date.strip(), "%Y-%m-%d").replace(tzinfo=zone)
    except ValueError as exc:
        raise AdStop("The start date must look like 2026-12-24.") from exc
    if day.date() < now.astimezone(zone).date():
        raise AdStop("The start date is in the past.")
    return max(day, now)


# ---------- building ----------
async def build_paused(
    gateway: IntegrationGateway, user_id: str, *, account: dict[str, Any], page: dict[str, Any],
    name: str, goal: str, category: str, budget_minor: int, audience: dict[str, Any],
    schedule: dict[str, Any], ad: dict[str, Any], image_link: str | None = None,
) -> dict[str, Any]:
    """Create the campaign, ad set and ad in Meta with the campaign PAUSED, then read the budget
    back. Returns the exact payload the user approves to turn it on.

    `image_link` is the temporary link of an uploaded picture. Meta copies the picture while the
    ad is made; the payload keeps the picture's own reference and fingerprint."""
    meta_ads.check_audience(audience, category)
    meta_ads.check_ad(ad)
    try:  # Meta copies the image when the ad is made, so it must still be the one that was saved
        await media.verify_unchanged(ad["image"], meta_ads.IMAGE_TYPES)
    except ActionRejectedError as exc:
        raise AdStop(f"{exc}. Nothing was created.") from exc
    sent_ad = {**ad, "image": {**ad["image"], "url": image_link}} if image_link else ad
    made: dict[str, str] = {}

    def work(session: DraftSession) -> None:
        made["campaign"] = meta_ads.created_id(session.run(
            meta_ads.CREATE_CAMPAIGN_TOOL,
            meta_ads.campaign_arguments(
                account=account, name=name, goal=goal, budget_minor=budget_minor,
                category=category,
            ),
        ))
        made["ad_set"] = meta_ads.created_id(session.run(
            meta_ads.CREATE_AD_SET_TOOL,
            meta_ads.ad_set_arguments(
                account=account, campaign_id=made["campaign"], name=name, goal=goal,
                page_id=page["id"], audience=audience, start=schedule["start"],
                end=schedule["end"],
            ),
        ))
        made["ad"] = meta_ads.created_id(session.run(
            meta_ads.CREATE_AD_TOOL,
            meta_ads.ad_arguments(
                account=account, ad_set_id=made["ad_set"], name=name, page_id=page["id"],
                ad=sent_ad,
            ),
        ))

    try:
        await gateway.run_private_draft(
            user_id=user_id, toolkit_slug=meta_ads.TOOLKIT, work=work
        )
    except Exception as exc:  # say what may be left behind, whatever went wrong
        reason = str(exc) if isinstance(exc, ToolExecutionError | ValueError) else "no answer"
        if made:
            left = f'An unfinished campaign called "{name}" is in the ad account. It is paused'
        else:
            left = f'Check Meta Ads Manager for a campaign called "{name}". If it exists, it is paused'
        raise AdStop(
            f"Meta didn't accept the campaign ({reason[:300]}). {left} and spends nothing."
        ) from exc

    campaign = {"id": made["campaign"], "name": name}
    await _check_saved_budget(gateway, user_id, account, campaign, budget_minor)
    return meta_ads.build_launch_payload(
        campaign=campaign, account=account, budget_minor=budget_minor,
        details={
            "goal": goal, "category": category, "page": {"id": page["id"], "name": page["name"]},
            "audience": audience, "schedule": schedule, "ad": ad,
            "ad_set_id": made["ad_set"], "ad_id": made["ad"],
        },
    )


async def _current(
    gateway: IntegrationGateway, user_id: str, account_id: str, campaign_id: str
) -> dict[str, Any]:
    rows = await campaigns(gateway, user_id, account_id)
    found = next((c for c in rows if c["id"] == campaign_id), None)
    if found is None:
        raise AdStop("I can't find that campaign in the ad account any more.")
    return found


async def _check_saved_budget(
    gateway: IntegrationGateway, user_id: str, account: dict[str, Any],
    campaign: dict[str, str], budget_minor: int,
) -> dict[str, Any]:
    current = await _current(gateway, user_id, account["id"], campaign["id"])
    if current["daily_budget"] != budget_minor or current["lifetime_budget"]:
        saved = current["daily_budget"]
        shown = meta_ads.money(saved, account["currency"]) if saved else "no daily budget"
        raise AdStop(
            f"Meta has {shown} for {campaign['name']}, not "
            f"{meta_ads.money(budget_minor, account['currency'])}. I stopped, so the campaign "
            "can't be turned on with the wrong budget."
        )
    return current


# ---------- last checks before an approved call ----------
async def guard_launch(context: GuardContext, payload: dict[str, Any]) -> None:
    try:
        account, campaign = payload["account"], payload["campaign"]
        current = await _check_saved_budget(
            context.gateway, context.user_id, account, campaign, payload["budget_minor"]
        )
        if current["status"] != "PAUSED":
            raise AdStop(f"{campaign['name']} is {current['status'].lower()}, not paused.")
        if payload["details"] is not None:
            await _check_saved_schedule(context, account, campaign, payload["details"])
        await check_limit(
            context.db, context.gateway, workspace_id=context.workspace_id,
            user_id=context.user_id, account=account, budget_minor=payload["budget_minor"],
            campaign_id=campaign["id"],
        )
    except AdStop as exc:
        raise ActionRejectedError(exc.message) from exc


async def _check_saved_schedule(
    context: GuardContext, account: dict[str, Any], campaign: dict[str, str],
    details: dict[str, Any],
) -> None:
    """The campaign still holds only the approved ad set, ending when the user approved."""
    data = await _read(
        context.gateway, context.user_id, meta_ads.AD_SETS_TOOL,
        meta_ads.ad_sets_arguments(account["id"]),
    )
    inside = [s for s in meta_ads.ad_sets_from(data) if s["campaign_id"] == campaign["id"]]
    if [s["id"] for s in inside] != [details["ad_set_id"]]:
        raise AdStop("The campaign's audiences changed after it was prepared.")
    end = meta_ads.parse_time(details["schedule"]["end"])
    if end is None or inside[0]["end_time"] != end:
        raise AdStop("The campaign's end date changed after it was prepared.")
    if end <= datetime.now(UTC):
        raise AdStop("The campaign's end date has passed. Ask for new dates.")


async def guard_change(context: GuardContext, payload: dict[str, Any]) -> None:
    if payload["change"] == "pause":  # stopping spend is never held back by another check
        return
    try:
        account, campaign = payload["account"], payload["campaign"]
        await _check_saved_budget(
            context.gateway, context.user_id, account, campaign, payload["old_budget_minor"]
        )
        await check_limit(
            context.db, context.gateway, workspace_id=context.workspace_id,
            user_id=context.user_id, account=account, budget_minor=payload["budget_minor"],
            campaign_id=campaign["id"],
        )
    except AdStop as exc:
        raise ActionRejectedError(exc.message) from exc


async def guard_delete(context: GuardContext, payload: dict[str, Any]) -> None:
    try:
        current = await _current(
            context.gateway, context.user_id, payload["account"]["id"], payload["campaign"]["id"]
        )
    except AdStop as exc:
        raise ActionRejectedError(exc.message) from exc
    if current["status"] != "PAUSED":
        raise ActionRejectedError("Only a paused campaign can be deleted.")
