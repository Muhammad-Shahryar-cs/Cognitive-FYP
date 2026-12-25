"""The ads team's tools: design an ad, plan a campaign, build it paused, change it, read results.

    Ad Designer          save_ad
    Campaign Planner     read_ad_accounts, find_ad_audience, save_campaign_plan
    Ads Operator         build_campaign, list_ad_campaigns, propose_campaign_change
    Performance Analyst  read_ad_results, list_ad_campaigns

build_campaign takes no values from the model: it uses the saved ad and plan, so what one agent
saved is what gets built. The campaign is created paused; turning it on is the approved step.
"""

from datetime import UTC, datetime
from typing import Any

from agents import FunctionTool, RunContextWrapper, function_tool

from cognitive_mesh.integrations import media, meta_ads
from cognitive_mesh.integrations.gateway import ActionRejectedError
from cognitive_mesh.manager.context import ManagerContext, ReadRecord
from cognitive_mesh.manager.plan import ProposalError
from cognitive_mesh.manager.provenance import Source
from cognitive_mesh.manager.state import AdDraft, CampaignPlan
from cognitive_mesh.manager.tools.common import not_connected, not_prepared, queued
from cognitive_mesh.manager.tools.read import run_read
from cognitive_mesh.services import ad_campaigns, uploads
from cognitive_mesh.services.ad_campaigns import AdStop

Ctx = RunContextWrapper[ManagerContext]
_FROM_USER: frozenset[Source] = frozenset({"user"})
_USER_OR_MEMORY: frozenset[Source] = frozenset({"user", "memory"})
PERIODS = ("today", "yesterday", "last_7d", "last_30d", "this_month", "last_month")
MAX_CITIES = 5
MAX_INTERESTS = 10
USER_WORDS = "the user's own words"


# ---------- Ad Designer ----------
@function_tool
async def save_ad(ctx: Ctx, text: str, image_url: str, website_url: str, button: str) -> str:
    """Save the finished ad, so it can be shown to the user and used in a campaign.

    Args:
        text: The ad's text, exactly as people will see it.
        image_url: The link of the picture the user attached, copied exactly, or an https link to
            a JPEG or PNG image the user wrote.
        website_url: The https link people open when they tap the ad, from the user.
        button: One of LEARN_MORE, SHOP_NOW, SIGN_UP, BOOK_NOW, CONTACT_US, GET_OFFER, DOWNLOAD,
            SUBSCRIBE, WATCH_MORE, DONATE_NOW or NO_BUTTON.
    """
    context = ctx.context
    image_link, link = image_url.strip(), website_url.strip()
    if not image_link:
        context.file_needed = "image"
        return not_prepared(
            "the ad needs a picture. Ask the user to add one in the chat, and set needs_file to "
            "image on that open task."
        )
    if not link:
        return not_prepared("the ad needs the link people open. Ask the user for it.")
    try:
        context.provenance.require("image_url", image_link, _FROM_USER)
        context.provenance.require("website_url", link, _USER_OR_MEMORY)
        attached = await uploads.find(context.db, context.workspace_id, image_link)
        if attached is None:
            fetched = await media.fetch_image(
                image_link, allowed_types=meta_ads.IMAGE_TYPES, max_bytes=meta_ads.MAX_IMAGE_BYTES
            )
            image = fetched.as_payload()
        elif attached.kind == "video":
            context.file_needed = "image"
            return not_prepared("video ads aren't available yet. Ask the user for a picture.")
        else:
            image = uploads.record(attached)
        ad = AdDraft(
            message=text.strip(), image=image, website_url=link,
            button=button.strip().upper() or "LEARN_MORE",
        )
        meta_ads.check_ad(ad.model_dump())
    except (uploads.UploadError, ValueError) as exc:
        return not_prepared(str(exc))
    context.ad = ad
    context.reads.append(ReadRecord("save_ad", "ads", ok=True))
    return (
        "Ad saved. Show it to the user, or hand it to the Campaign Planner to plan its campaign. "
        "Nothing exists in Meta yet."
    )


# ---------- Campaign Planner ----------
@function_tool
async def read_ad_accounts(ctx: Ctx) -> str:
    """See the user's ad accounts, the Facebook Pages each can advertise for, the daily ad limit
    set in Settings, and what active campaigns already use per day."""
    context = ctx.context

    async def work() -> str:
        limit = await ad_campaigns.daily_limit(context.db, context.workspace_id)
        lines = [f"Daily ad limit: {limit}" if limit else ad_campaigns.NO_LIMIT]
        for account in await ad_campaigns.accounts(context.gateway, context.user_id):
            line = f"- {account['name']} ({account['id']}), currency {account['currency']}"
            if not account["usable"]:
                lines.append(f"{line}: can't run ads now; the user must check it in Meta")
                continue
            pages = await ad_campaigns.pages(context.gateway, context.user_id, account["id"])
            running = await ad_campaigns.running_now(
                context.gateway, context.user_id, account["id"]
            )
            used = meta_ads.money(running.daily_minor, account["currency"])
            line += f". Active campaigns use {used} a day"
            if running.lifetime_campaigns:
                line += f", plus {running.lifetime_campaigns} with a total budget"
            names = ", ".join(page["name"] for page in pages) or "none"
            lines.append(f"{line}. Pages: {names}")
        return "\n".join(lines) if len(lines) > 1 else f"{lines[0]}\nNo ad account was found."

    return await run_read(
        ctx, tool="read_ad_accounts", toolkit=meta_ads.TOOLKIT, label="ad accounts", work=work
    )


@function_tool
async def find_ad_audience(ctx: Ctx, kind: str, search: str) -> str:
    """Find Meta's id for a city or an interest. Plans can only use ids found here.

    Args:
        kind: "city" or "interest".
        search: One name, such as "Lahore" or "coffee".
    """
    context = ctx.context
    if kind not in ("city", "interest") or not search.strip():
        return 'kind must be "city" or "interest", with one name to search for.'

    async def work() -> str:
        arguments: dict[str, Any] = {"q": search.strip(), "limit": 8}
        if kind == "city":
            arguments |= {"type": "adgeolocation", "location_types": ["city"]}
        else:
            arguments |= {"type": "adinterest"}
        data = await context.gateway.execute_read_only(
            user_id=context.user_id, toolkit_slug=meta_ads.TOOLKIT,
            tool_slug=meta_ads.SEARCH_TOOL, arguments=arguments,
        )
        options = meta_ads.audience_options(data, kind)
        for option in options:
            context.ad_options[f"{kind}:{option['id']}"] = option["name"]
        if not options:
            return f"Meta has no {kind} called {search}."
        return "\n".join(f"- id {o['id']}: {o['name']}{o['detail']}" for o in options)

    return await run_read(
        ctx, tool="find_ad_audience", toolkit=meta_ads.TOOLKIT, label=search, work=work
    )


def _options(context: ManagerContext, kind: str, ids: list[str], most: int) -> list[dict[str, str]]:
    chosen = []
    for option_id in dict.fromkeys(i.strip() for i in ids if i.strip()):
        name = context.ad_options.get(f"{kind}:{option_id}")
        if name is None:
            raise AdStop(f"find the {kind} {option_id} with find_ad_audience first.")
        chosen.append({"id": option_id, "name": name})
    if len(chosen) > most:
        raise AdStop(f"use at most {most} per plan.")
    return chosen


def budget_origin(context: ManagerContext, amount: float) -> str:
    """The card's note on the budget. "20 a day" is the user's own; "100 for 5 days" is not,
    because an agent worked out the daily amount, so the user is asked to check it."""
    exact = f"{amount:,.2f}"
    forms = {exact, exact.removesuffix(".00"), exact.rstrip("0").rstrip(".")}
    forms |= {form.replace(",", "") for form in forms}
    said = any(
        meta_ads.mentions_number(evidence.text, form)
        for evidence in context.provenance.items if evidence.source == "user"
        for form in forms
    )
    return USER_WORDS if said else "worked out by the ads team; check it before approving"


@function_tool
async def save_campaign_plan(
    ctx: Ctx, name: str, goal: str, category: str, daily_budget: float, days: int,
    start_date: str, countries: list[str], city_ids: list[str], radius_miles: int, age_min: int,
    age_max: int, gender: str, interest_ids: list[str], ad_account: str, page: str,
) -> str:
    """Save the campaign plan after checking it against the ad account and the daily limit.

    Args:
        name: A short campaign name the user will recognise.
        goal: "traffic", "awareness" or "engagement".
        category: "none", or "housing", "credit" or "employment" when the ad is about those.
        daily_budget: The amount per day in the ad account's currency, as the user said it.
        days: How many days it runs, 1 to 90.
        start_date: "2026-12-24", or empty to start when the user approves.
        countries: Two-letter codes such as ["PK"]. Empty when using cities.
        city_ids: Ids from find_ad_audience. Empty when using countries.
        radius_miles: 10 to 50 around each city. 0 when using countries.
        age_min: 18 or more.
        age_max: 65 or less; 65 means 65 and older.
        gender: "all", "men" or "women".
        interest_ids: Ids from find_ad_audience, or empty for a broad audience.
        ad_account: The account's name. Empty when there is only one.
        page: The Facebook Page's name. Empty when there is only one.
    """
    context = ctx.context
    if not context.is_connected(meta_ads.TOOLKIT):
        return not_connected(meta_ads.APP)
    goal, category = goal.strip().lower(), category.strip().lower() or "none"
    title = " ".join(name.split())[:100]
    try:
        if not title:
            raise AdStop("give the campaign a name.")
        if goal not in meta_ads.GOALS:
            raise AdStop(f"the goal must be one of: {', '.join(meta_ads.GOALS)}.")
        if category not in meta_ads.SPECIAL_CATEGORIES:
            raise AdStop(f"the category must be one of: {', '.join(meta_ads.SPECIAL_CATEGORIES)}.")
        cities = _options(context, "city", city_ids, MAX_CITIES)
        audience = {
            "countries": sorted({c.strip().upper() for c in countries if c.strip()}),
            "cities": cities,
            "radius_miles": radius_miles if cities else None,
            "age_min": age_min, "age_max": age_max, "gender": gender.strip().lower() or "all",
            "interests": _options(context, "interest", interest_ids, MAX_INTERESTS),
        }
        meta_ads.check_audience(audience, category)
        account = await ad_campaigns.pick_account(context.gateway, context.user_id, ad_account)
        chosen_page = await ad_campaigns.pick_page(
            context.gateway, context.user_id, account["id"], page
        )
        start = ad_campaigns.start_time(start_date, account["timezone"], datetime.now(UTC))
        meta_ads.schedule(start, days)  # checks the length
        budget = meta_ads.to_minor(daily_budget, account["currency"])
        await ad_campaigns.check_limit(
            context.db, context.gateway, workspace_id=context.workspace_id,
            user_id=context.user_id, account=account, budget_minor=budget,
        )
    except (AdStop, ValueError) as exc:
        return not_prepared(str(exc))
    total = meta_ads.money(budget * days, account["currency"])
    summary = (
        f"{title}: {goal}, {meta_ads.money(budget, account['currency'])} a day for {days} days "
        f"(about {total}), {meta_ads.describe_audience(audience)}, as {chosen_page['name']}"
    )
    context.campaign_plan = CampaignPlan(
        name=title, goal=goal, category=category, budget_minor=budget, days=days,
        start_date=start_date.strip(), audience=audience, account=account, page=chosen_page,
        budget_origin=budget_origin(context, daily_budget), summary=summary,
    )
    context.reads.append(ReadRecord("save_campaign_plan", "ads", ok=True))
    return (
        f"Plan saved: {summary}. Hand it to the Ads Operator to build. "
        "Nothing exists in Meta yet."
    )


# ---------- Ads Operator ----------
@function_tool
async def build_campaign(ctx: Ctx) -> str:
    """Build the saved ad and plan in Meta as a PAUSED campaign, and prepare the approval that
    turns it on. It spends nothing until the user approves. Call it once."""
    context = ctx.context
    if context.built_campaign:
        return f"Already done in this turn. {context.built_campaign}"
    if not context.is_connected(meta_ads.TOOLKIT):
        return not_connected(meta_ads.APP)
    ad, plan = context.current_ad, context.current_plan
    if ad is None:
        return not_prepared("no ad is saved. Hand to the Ad Designer.")
    if plan is None:
        return not_prepared("no campaign plan is saved. Hand to the Campaign Planner.")
    account = plan.account
    try:
        # The plan can be from an earlier message, so the limit and dates are checked again.
        await ad_campaigns.check_limit(
            context.db, context.gateway, workspace_id=context.workspace_id,
            user_id=context.user_id, account=account, budget_minor=plan.budget_minor,
        )
        start = ad_campaigns.start_time(plan.start_date, account["timezone"], datetime.now(UTC))
        schedule = meta_ads.schedule(start, plan.days)
        image_link = await uploads.public_link(
            context.db, context.gateway, user_id=context.user_id,
            workspace_id=context.workspace_id, toolkit=meta_ads.TOOLKIT, media=ad.image,
        )
        # Set before building: if it fails half-way, this turn must not build a second one.
        context.built_campaign = "It did not finish; tell the user what happened."
        payload = await ad_campaigns.build_paused(
            context.gateway, context.user_id, account=account, page=plan.page, name=plan.name,
            goal=plan.goal, category=plan.category, budget_minor=plan.budget_minor,
            audience=plan.audience, schedule=schedule, ad=ad.model_dump(), image_link=image_link,
        )
        step = context.plan.add(
            action_type=meta_ads.LAUNCH_ACTION, payload=payload,
            summary=f"Turn on {plan.summary}, ending {schedule['end'][:10]}",
            evidence=(
                ("ad text", "written by the Ad Designer; review it before approving"),
                ("daily budget", plan.budget_origin),
                ("audience", "chosen by the Campaign Planner; check it before approving"),
            ),
        )
    except (ActionRejectedError, AdStop, ProposalError, ValueError) as exc:
        return not_prepared(str(exc))
    context.built_campaign = queued(step.key, step.summary)
    return f"The campaign is in Meta, paused. {context.built_campaign}"


@function_tool
async def list_ad_campaigns(ctx: Ctx) -> str:
    """List the user's Meta campaigns: name, whether it is running, and its budget."""
    context = ctx.context

    async def work() -> str:
        lines = []
        for account in await ad_campaigns.accounts(context.gateway, context.user_id):
            rows = await ad_campaigns.campaigns(context.gateway, context.user_id, account["id"])
            for row in rows[:20]:
                if row["daily_budget"]:
                    budget = f"{meta_ads.money(row['daily_budget'], account['currency'])} a day"
                elif row["lifetime_budget"]:
                    total = meta_ads.money(row["lifetime_budget"], account["currency"])
                    budget = f"{total} in total"
                else:
                    budget = "budget set on its ad sets"
                state = row["effective_status"].replace("_", " ").lower()
                lines.append(f"- {row['name']} (id {row['id']}): {state}, {budget}")
        return "\n".join(lines) or "There are no campaigns yet."

    return await run_read(
        ctx, tool="list_ad_campaigns", toolkit=meta_ads.TOOLKIT, label="campaigns", work=work
    )


async def _change(
    context: ManagerContext, account: dict[str, Any], found: dict[str, Any], change: str,
    daily_budget: float,
) -> tuple[str, dict[str, Any], str]:
    """(action, payload, summary) for one change to the campaign that was found."""
    target = {"id": found["id"], "name": found["name"]}
    currency, old = account["currency"], found["daily_budget"]
    if change == "pause":
        payload = meta_ads.build_change_payload(
            campaign=target, account=account, change="pause", old_budget_minor=old,
            budget_minor=None,
        )
        return meta_ads.CHANGE_ACTION, payload, f"Pause {found['name']}"
    if change == "delete":
        if found["status"] != "PAUSED":
            raise AdStop("only a paused campaign can be deleted. Pause it first.")
        payload = meta_ads.build_delete_payload(campaign=target, account=account)
        return meta_ads.DELETE_ACTION, payload, f"Delete {found['name']} for good"
    if change not in ("resume", "budget"):
        raise AdStop('change must be "pause", "resume", "budget" or "delete".')
    if not old:
        raise AdStop(
            "this campaign has no daily budget of its own, so it can't be checked against the "
            "daily limit. The user can change it in Meta Ads Manager."
        )
    if change == "resume" and found["status"] != "PAUSED":
        raise AdStop(f"{found['name']} is not paused.")
    new = old if change == "resume" else meta_ads.to_minor(daily_budget, currency)
    await ad_campaigns.check_limit(
        context.db, context.gateway, workspace_id=context.workspace_id,
        user_id=context.user_id, account=account, budget_minor=new, campaign_id=found["id"],
    )
    if change == "resume":
        payload = meta_ads.build_launch_payload(
            campaign=target, account=account, budget_minor=old, details=None
        )
        summary = f"Turn on {found['name']} at {meta_ads.money(old, currency)} a day"
        return meta_ads.LAUNCH_ACTION, payload, summary
    payload = meta_ads.build_change_payload(
        campaign=target, account=account, change="budget", old_budget_minor=old,
        budget_minor=new,
    )
    summary = (
        f"Change {found['name']} from {meta_ads.money(old, currency)} to "
        f"{meta_ads.money(new, currency)} a day"
    )
    return meta_ads.CHANGE_ACTION, payload, summary


@function_tool
async def propose_campaign_change(
    ctx: Ctx, campaign: str, change: str, daily_budget: float
) -> str:
    """Prepare one change to an existing campaign for approval.

    Args:
        campaign: The campaign's name or id, as list_ad_campaigns shows it.
        change: "pause", "resume", "budget" or "delete".
        daily_budget: For "budget": the new amount per day. Otherwise 0.
    """
    context = ctx.context
    if not context.is_connected(meta_ads.TOOLKIT):
        return not_connected(meta_ads.APP)
    change = change.strip().lower()
    evidence = [("campaign", "read from the user's ad account")]
    if change == "budget":
        evidence.append(("daily budget", budget_origin(context, daily_budget)))
    try:
        account, found = await ad_campaigns.pick_campaign(
            context.gateway, context.user_id, campaign
        )
        action, payload, summary = await _change(context, account, found, change, daily_budget)
        step = context.plan.add(
            action_type=action, payload=payload, summary=summary, evidence=tuple(evidence)
        )
    except (AdStop, ProposalError, ValueError) as exc:
        return not_prepared(str(exc))
    return queued(step.key, step.summary)


# ---------- Performance Analyst ----------
@function_tool
async def read_ad_results(ctx: Ctx, period: str, level: str) -> str:
    """Read how the user's Meta ads did: money spent, views, people reached, clicks and costs.

    Args:
        period: "today", "yesterday", "last_7d", "last_30d", "this_month" or "last_month".
        level: "campaign" to compare campaigns, or "ad" to compare single ads.
    """
    context = ctx.context
    if period not in PERIODS or level not in ("campaign", "ad"):
        return f'period must be one of {", ".join(PERIODS)}, and level "campaign" or "ad".'

    async def work() -> str:
        lines = []
        for account in await ad_campaigns.accounts(context.gateway, context.user_id):
            data = await context.gateway.execute_read_only(
                user_id=context.user_id, toolkit_slug=meta_ads.TOOLKIT,
                tool_slug=meta_ads.INSIGHTS_TOOL,
                arguments=meta_ads.insights_arguments(account["id"], level, period),
            )
            lines += meta_ads.describe_insights(data, level, account["currency"])
            if meta_ads.has_more(data):
                lines.append("- There are more results than shown here.")
        return "\n".join(lines) or "No ads ran in this period."

    return await run_read(
        ctx, tool="read_ad_results", toolkit=meta_ads.TOOLKIT, label=f"{level} {period}", work=work
    )


ADS_TOOLS: tuple[FunctionTool, ...] = (
    save_ad,
    read_ad_accounts,
    find_ad_audience,
    save_campaign_plan,
    build_campaign,
    list_ad_campaigns,
    propose_campaign_change,
    read_ad_results,
)
