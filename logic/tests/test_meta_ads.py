"""The ads team: an ad is designed, planned under the user's daily limit, built PAUSED, and only an
approval turns it on. Offline: a fake Meta account and a scripted model. Nothing is ever spent."""

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from agents.testing import ScriptedModel, function_call
from fastapi import FastAPI
from sqlalchemy import select

from cognitive_mesh.capabilities import draft_call_allowed
from cognitive_mesh.integrations import meta_ads
from cognitive_mesh.integrations.gateway import IntegrationUnavailableError, ToolExecutionError
from cognitive_mesh.manager.agent import build_team
from cognitive_mesh.models import WorkflowStep
from cognitive_mesh.services.ad_campaigns import AdStop, start_time
from tests.conftest import FakeGateway, auth_headers
from tests.test_manager_agent import ALICE, hand, manager_state, reply_step, say, stored_route
from tests.test_runner import status
from tests.test_sheets import last_reply, new_chat
from tests.test_social_posts import IMAGE_URL, connect, images, jpeg  # noqa: F401

SCOPES = ["ads_management", "ads_read", "pages_show_list", "pages_read_engagement"]
SITE = "https://shop.example.com/sale"
AD_TEXT = "Winter coats are here. Warm, light and ready for Lahore mornings."
REQUEST = (
    f"run an ad for our winter coats, 20 USD a day for 7 days in Lahore. image {IMAGE_URL} "
    f"and send people to {SITE}"
)


class FakeMeta:
    """A Meta ad account. It stores what was created, like the real one, and returns budgets as
    text in cents."""

    def __init__(self) -> None:
        self.accounts: list[dict[str, Any]] = [{
            "id": "act_100", "account_id": "100", "name": "Shop", "currency": "USD",
            "account_status": 1, "timezone_name": "Asia/Karachi",
        }]
        self.pages = [{"id": "900", "name": "Winter Shop"}]
        self.campaigns: list[dict[str, Any]] = []
        self.ad_sets: list[dict[str, Any]] = []
        self.ads: list[dict[str, Any]] = []
        self.created: list[tuple[str, dict[str, Any]]] = []
        self.cents_per_unit = 100
        self.fail_on = ""
        self.insights: list[dict[str, Any]] = []
        self._next = 5000

    def _id(self) -> str:
        self._next += 1
        return str(self._next)

    def add_campaign(self, name: str, status_: str, daily: int | None) -> dict[str, Any]:
        row = {"id": self._id(), "name": name, "status": status_, "effective_status": status_,
               "objective": "OUTCOME_TRAFFIC",
               "daily_budget": str(daily) if daily is not None else None}
        self.campaigns.insert(0, row)
        return row

    def read(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        wanted = arguments.get("effective_status")
        if tool == meta_ads.ACCOUNTS_TOOL:
            return {"data": self.accounts}
        if tool == meta_ads.PAGES_TOOL:
            return {"promotable_pages": self.pages, "has_more": False}
        if tool == meta_ads.CAMPAIGNS_TOOL:
            rows = self.campaigns
        elif tool == meta_ads.AD_SETS_TOOL:
            rows = self.ad_sets
        elif tool == meta_ads.SEARCH_TOOL:
            if arguments["type"] == "adgeolocation":
                return {"data": [{"key": "77", "name": "Lahore", "region": "Punjab",
                                  "country_name": "Pakistan", "type": "city"}]}
            return {"data": [{"id": "6003", "name": "Coats", "audience_size_upper_bound": 900000}]}
        else:
            return {"data": self.insights}
        return {"data": [r for r in rows if not wanted or r["effective_status"] in wanted]}

    def create(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if tool == self.fail_on:
            raise ToolExecutionError(f"{tool}: (#100) Invalid parameter")
        self.created.append((tool, arguments))
        if tool == meta_ads.CREATE_CAMPAIGN_TOOL:
            cents = int(arguments["daily_budget"] * self.cents_per_unit)
            row = self.add_campaign(arguments["name"], arguments["status"], cents)
        elif tool == meta_ads.CREATE_AD_SET_TOOL:
            row = {"id": self._id(), "campaign_id": arguments["campaign_id"],
                   "effective_status": "CAMPAIGN_PAUSED", "end_time": arguments["end_time"]}
            self.ad_sets.insert(0, row)
        else:
            row = {"id": self._id()}
            self.ads.append(row)
        return {"id": row["id"], "success": True}


@pytest.fixture
def meta(gateway: FakeGateway, monkeypatch: pytest.MonkeyPatch) -> FakeMeta:
    fake = FakeMeta()
    original_read = gateway.execute_read_only

    async def read(*, user_id: str, toolkit_slug: str, tool_slug: str, arguments: dict) -> Any:
        await original_read(user_id=user_id, toolkit_slug=toolkit_slug, tool_slug=tool_slug,
                            arguments=arguments)  # keeps the allowlist check
        return fake.read(tool_slug, arguments)

    async def draft(*, user_id: str, toolkit_slug: str, work: Any) -> Any:
        class Session:
            def run(self, tool_slug: str, arguments: dict) -> dict:
                assert draft_call_allowed(tool_slug, arguments), (tool_slug, arguments)
                return fake.create(tool_slug, arguments)

        return work(Session())

    monkeypatch.setattr(gateway, "execute_read_only", read)
    monkeypatch.setattr(gateway, "run_private_draft", draft)
    gateway.publish_response = {"success": True}
    return fake


async def set_limit(client: httpx.AsyncClient, amount: float, currency: str = "USD") -> None:
    response = await client.put(
        "/api/workspace/ad-limit", headers=ALICE, json={"amount": amount, "currency": currency}
    )
    assert response.status_code == 200, response.text


def save_ad(**changes: Any) -> dict:
    args = {"text": AD_TEXT, "image_url": IMAGE_URL, "website_url": SITE, "button": "SHOP_NOW"}
    return function_call("save_ad", args | changes, call_id="ad1")


def find_city() -> list:
    return [function_call("find_ad_audience", {"kind": "city", "search": "Lahore"}, call_id="c1")]


def save_plan(call_id: str = "pl1", **changes: Any) -> dict:
    args = {
        "name": "Winter coats", "goal": "traffic", "category": "none", "daily_budget": 20.0,
        "days": 7, "start_date": "", "countries": [], "city_ids": ["77"], "radius_miles": 15,
        "age_min": 18, "age_max": 65, "gender": "all", "interest_ids": [], "ad_account": "",
        "page": "",
    }
    return function_call("save_campaign_plan", args | changes, call_id=call_id)


def build(call_id: str = "b1") -> list:
    return [function_call("build_campaign", {}, call_id=call_id)]


def change(campaign: str, kind: str, budget: float = 0) -> list:
    return [function_call(
        "propose_campaign_change",
        {"campaign": campaign, "change": kind, "daily_budget": budget}, call_id="ch1",
    )]


def whole_flow() -> list:
    return [
        hand("ad_designer", "write the winter coats ad", then="Campaign Planner, Ads Operator"),
        [save_ad(), *hand("campaign_planner", "plan 20 USD a day for 7 days", call_id="h2")],
        find_city(),
        [save_plan(), *hand("ads_operator", "build it", call_id="h3")],
        build(),
        reply_step("Your campaign is built and paused. Approve it to turn it on.", []),
    ]


async def open_run(client: httpx.AsyncClient, chat: str) -> dict:
    (run,) = (await client.get(f"/api/workflow-runs?chat_id={chat}", headers=ALICE)).json()
    return run


async def approve(client: httpx.AsyncClient, app: FastAPI, chat: str) -> None:
    run = await open_run(client, chat)
    response = await client.post(
        f"/api/workflow-runs/{run['id']}/approve", headers=ALICE,
        json={"plan_hash": run["plan_hash"], "gate": 0},
    )
    assert response.status_code == 200, response.text
    for _ in range(3):
        await app.state.runner.run_once()


async def step_error(app: FastAPI) -> str:
    async with app.state.db.sessionmaker() as s:
        return await s.scalar(select(WorkflowStep.error)) or ""


async def ready(client: httpx.AsyncClient, app: FastAPI, limit: float = 50) -> str:
    await connect(client, app, "metaads", SCOPES)
    await set_limit(client, limit)
    return await new_chat(client)


# ---------- the whole path ----------
async def test_an_ad_is_designed_planned_built_paused_then_launched_by_one_approval(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel,
    meta: FakeMeta, images: dict,  # noqa: F811
) -> None:
    chat = await ready(mclient, manager_app)
    model.extend(whole_flow())

    task = await say(mclient, manager_app, chat, REQUEST)

    model.assert_complete()
    assert await status(mclient, task) == "AWAITING_APPROVAL"
    assert [tool for tool, _ in meta.created] == [
        meta_ads.CREATE_CAMPAIGN_TOOL, meta_ads.CREATE_AD_SET_TOOL, meta_ads.CREATE_AD_TOOL,
    ]
    campaign, ad_set, ad = (arguments for _, arguments in meta.created)
    assert campaign["status"] == "PAUSED" and campaign["daily_budget"] == 20
    assert campaign["special_ad_categories"] == ["NONE"]
    assert ad_set["targeting"]["locations"] == ["77"]
    assert ad_set["targeting"]["targeting_automation"] == {"advantage_audience": 0}
    assert ad["creative"]["message"] == AD_TEXT and ad["creative"]["image_url"] == IMAGE_URL
    assert gateway.publish_calls == []  # nothing is live before approval

    route = await stored_route(manager_app, task)
    assert [(h["from"], h["to"]) for h in route["team"]] == [
        ("Manager", "Ad Designer"), ("Ad Designer", "Campaign Planner"),
        ("Campaign Planner", "Ads Operator"),
    ]
    step = route["plan"][0]
    assert "USD 20.00 a day for 7 days (about USD 140.00)" in step["summary"]
    assert ["daily budget", "the user's own words"] in step["evidence"]

    await approve(mclient, manager_app, chat)

    (call,) = gateway.publish_calls
    assert call["tool"] == meta_ads.STATUS_TOOL
    assert call["arguments"] == {"object_id": meta.campaigns[0]["id"], "status": "ACTIVE"}
    assert (await last_reply(mclient, chat)).startswith("Done.")


async def test_each_ads_agent_gets_its_own_playbook_and_tools() -> None:
    team = build_team(ScriptedModel())
    owned = {key: {t.name for t in team[key].tools} - {"reply_to_user"}
             for key in ("ad_designer", "campaign_planner", "ads_operator", "ads_analyst")}
    assert owned["ad_designer"] == {"save_ad"}
    assert owned["campaign_planner"] == {
        "read_ad_accounts", "find_ad_audience", "save_campaign_plan",
    }
    assert owned["ads_operator"] == {
        "build_campaign", "list_ad_campaigns", "propose_campaign_change",
    }
    assert owned["ads_analyst"] == {"read_ad_results", "list_ad_campaigns"}


async def test_the_playbook_reaches_only_its_own_agent(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel
) -> None:
    model.extend([hand("ad_designer"), reply_step("Which image should I use?", [])])
    chat = await new_chat(mclient)
    await say(mclient, manager_app, chat, "make me an ad")
    assert "Your playbook" not in (model.calls[0].system_instructions or "")
    assert "Hook: the first line must work alone" in (model.calls[1].system_instructions or "")


async def test_the_saved_ad_and_plan_can_be_built_in_a_later_message(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel, meta: FakeMeta,
    images: dict,  # noqa: F811
) -> None:
    chat = await ready(mclient, manager_app)
    flow = whole_flow()
    model.extend([*flow[:3], [save_plan()], reply_step("Here is the plan. Build it?", [])])
    await say(mclient, manager_app, chat, REQUEST)
    assert meta.created == []
    saved = await manager_state(manager_app, chat)
    assert saved is not None and saved["campaign_plan"]["budget_minor"] == 2000

    model.extend([hand("ads_operator", call_id="h9"), build("b9"), reply_step("Ready.", [], "r9")])
    task = await say(mclient, manager_app, chat, "yes build it")
    assert "The saved campaign plan: Winter coats" in (model.calls[5].system_instructions or "")
    assert await status(mclient, task) == "AWAITING_APPROVAL"
    assert len(meta.created) == 3


# ---------- the daily limit ----------
@pytest.mark.parametrize(
    ("limit", "running", "says"),
    [
        (None, 0, "No daily ad limit is set"),
        (15, 0, "over your daily ad limit of USD 15.00"),
        (50, 4000, "active campaigns already use USD 40.00 a day"),
    ],
)
async def test_a_plan_over_the_limit_is_refused_and_nothing_is_built(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel, meta: FakeMeta,
    limit: float | None, running: int, says: str,
) -> None:
    await connect(mclient, manager_app, "metaads", SCOPES)
    if limit:
        await set_limit(mclient, limit)
    if running:
        meta.add_campaign("Old", "ACTIVE", running)
    model.extend([
        hand("campaign_planner"), find_city(), [save_plan()], reply_step("Over the limit.", []),
    ])
    chat = await new_chat(mclient)
    await say(mclient, manager_app, chat, REQUEST)
    assert says in str(model.calls[3].input)
    assert meta.created == []


async def test_budgets_on_active_ad_sets_count_towards_the_limit(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel, meta: FakeMeta
) -> None:
    chat = await ready(mclient, manager_app)
    old = meta.add_campaign("Old", "ACTIVE", None)
    meta.ad_sets.append({"id": "1", "campaign_id": old["id"], "effective_status": "ACTIVE",
                         "daily_budget": "4500"})
    model.extend([
        hand("campaign_planner"), find_city(), [save_plan()], reply_step("Over the limit.", []),
    ])
    await say(mclient, manager_app, chat, REQUEST)
    assert "active campaigns already use USD 45.00 a day" in str(model.calls[3].input)


async def test_the_limit_is_in_the_accounts_currency(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel, meta: FakeMeta
) -> None:
    await connect(mclient, manager_app, "metaads", SCOPES)
    await set_limit(mclient, 5000, "PKR")
    model.extend([
        hand("campaign_planner"), find_city(), [save_plan()], reply_step("Wrong currency.", []),
    ])
    chat = await new_chat(mclient)
    await say(mclient, manager_app, chat, REQUEST)
    assert "in PKR but this ad account uses USD" in str(model.calls[3].input)


async def test_only_the_owner_reads_and_changes_their_limit(client: httpx.AsyncClient) -> None:
    empty = {"amount": None, "currency": None}
    assert (await client.get("/api/workspace/ad-limit", headers=ALICE)).json() == empty
    await set_limit(client, 25.5)
    assert (await client.get("/api/workspace/ad-limit", headers=ALICE)).json() == {
        "amount": 25.5, "currency": "USD",
    }
    bob = auth_headers("user_bob")
    assert (await client.get("/api/workspace/ad-limit", headers=bob)).json() == empty
    assert (await client.get("/api/workspace/ad-limit")).status_code == 401
    for bad in ({"amount": 0, "currency": "USD"}, {"amount": 5, "currency": "usd"},
                {"amount": 1.005, "currency": "USD"}, {"amount": 9.5, "currency": "JPY"}):
        response = await client.put("/api/workspace/ad-limit", headers=ALICE, json=bad)
        assert response.status_code == 422, bad


# ---------- the last check before money can be spent ----------
def _raise_budget(meta: FakeMeta) -> None:
    meta.campaigns[0]["daily_budget"] = "20000"


def _move_end(meta: FakeMeta) -> None:
    later = datetime.now(UTC) + timedelta(days=60)
    meta.ad_sets[0]["end_time"] = later.isoformat()


def _add_ad_set(meta: FakeMeta) -> None:
    meta.ad_sets.append(dict(meta.ad_sets[0], id="999"))


def _already_on(meta: FakeMeta) -> None:
    meta.campaigns[0]["status"] = "ACTIVE"


def _another_campaign_started(meta: FakeMeta) -> None:
    meta.add_campaign("Other", "ACTIVE", 4000)


def _deleted(meta: FakeMeta) -> None:
    meta.campaigns.clear()


@pytest.mark.parametrize(
    ("tamper", "why"),
    [(_raise_budget, "Meta has USD 200.00"), (_move_end, "end date changed"),
     (_add_ad_set, "audiences changed"), (_already_on, "is active, not paused"),
     (_another_campaign_started, "already use USD 40.00 a day"),
     (_deleted, "can't find that campaign")],
)
async def test_a_launch_is_refused_if_anything_changed_after_approval_was_asked(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel,
    meta: FakeMeta, images: dict, tamper: Any, why: str,  # noqa: F811
) -> None:
    chat = await ready(mclient, manager_app)
    model.extend(whole_flow())
    task = await say(mclient, manager_app, chat, REQUEST)
    tamper(meta)

    await approve(mclient, manager_app, chat)

    assert gateway.publish_calls == []
    assert await status(mclient, task) == "FAILED"
    assert why in (await step_error(manager_app)) and why in (await last_reply(mclient, chat))
    assert (await last_reply(mclient, chat)).startswith("The approved changes didn't go through")


async def test_lowering_the_limit_after_the_plan_stops_the_launch(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel,
    meta: FakeMeta, images: dict,  # noqa: F811
) -> None:
    chat = await ready(mclient, manager_app)
    model.extend(whole_flow())
    await say(mclient, manager_app, chat, REQUEST)
    await set_limit(mclient, 10)
    await approve(mclient, manager_app, chat)
    assert gateway.publish_calls == []
    assert "over your daily ad limit of USD 10.00" in (await step_error(manager_app))


async def test_if_meta_cannot_be_checked_nothing_is_launched(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel,
    meta: FakeMeta, images: dict, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    chat = await ready(mclient, manager_app)
    model.extend(whole_flow())
    await say(mclient, manager_app, chat, REQUEST)

    async def down(**_: Any) -> Any:
        raise IntegrationUnavailableError("down")

    monkeypatch.setattr(gateway, "execute_read_only", down)
    await approve(mclient, manager_app, chat)
    assert gateway.publish_calls == []
    assert "couldn't reach Meta Ads" in (await step_error(manager_app))


# ---------- building ----------
@pytest.mark.parametrize("cents_per_unit", [1, 10_000])
async def test_a_budget_meta_saved_in_another_unit_never_gets_a_launch_card(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel, meta: FakeMeta,
    images: dict, cents_per_unit: int,  # noqa: F811
) -> None:
    meta.cents_per_unit = cents_per_unit
    chat = await ready(mclient, manager_app)
    model.extend(whole_flow())
    await say(mclient, manager_app, chat, REQUEST)
    assert "can't be turned on with the wrong budget" in str(model.calls[5].input)
    assert (await mclient.get(f"/api/workflow-runs?chat_id={chat}", headers=ALICE)).json() == []
    assert meta.campaigns[0]["status"] == "PAUSED"


async def test_a_half_built_campaign_is_reported_and_not_built_twice(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel, meta: FakeMeta,
    images: dict,  # noqa: F811
) -> None:
    meta.fail_on = meta_ads.CREATE_AD_SET_TOOL
    chat = await ready(mclient, manager_app)
    flow = whole_flow()
    model.extend([*flow[:5], build("b2"), reply_step("Meta didn't accept it.", [])])
    await say(mclient, manager_app, chat, REQUEST)
    assert "It is paused and spends nothing" in str(model.calls[5].input)
    assert "Already done in this turn" in str(model.calls[6].input)
    assert len(meta.campaigns) == 1 and meta.campaigns[0]["status"] == "PAUSED"


async def test_a_changed_image_stops_the_build(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel, meta: FakeMeta,
    images: dict,  # noqa: F811
) -> None:
    chat = await ready(mclient, manager_app)
    flow = whole_flow()
    model.extend([*flow[:3], [save_plan()], reply_step("Build it?", [])])
    await say(mclient, manager_app, chat, REQUEST)
    images[IMAGE_URL] = jpeg(900, 900)
    model.extend([hand("ads_operator", call_id="h9"), build("b9"), reply_step("Stopped.", [], "r9")])
    await say(mclient, manager_app, chat, "yes")
    assert "Nothing was created" in str(model.calls[7].input)
    assert meta.created == []


@pytest.mark.parametrize(
    "changes",
    [{"image_url": "https://evil.example/x.jpg"}, {"website_url": "https://evil.example"},
     {"image_url": ""}, {"button": "BUY_IT"}],
)
async def test_the_image_and_link_must_come_from_the_user(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel, images: dict,  # noqa: F811
    changes: dict,
) -> None:
    model.extend([hand("ad_designer"), [save_ad(**changes)], reply_step("I need a link.", [])])
    chat = await new_chat(mclient)
    await say(mclient, manager_app, chat, REQUEST)
    assert "Not prepared:" in str(model.calls[2].input)


async def test_a_city_must_come_from_metas_search(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel, meta: FakeMeta
) -> None:
    chat = await ready(mclient, manager_app)
    model.extend([hand("campaign_planner"), [save_plan()], reply_step("Which city?", [])])
    await say(mclient, manager_app, chat, REQUEST)
    assert "find the city 77 with find_ad_audience first" in str(model.calls[2].input)


# ---------- existing campaigns ----------
async def test_pausing_needs_approval_and_is_never_blocked_by_the_limit(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel,
    meta: FakeMeta,
) -> None:
    await connect(mclient, manager_app, "metaads", SCOPES)  # no limit set
    old = meta.add_campaign("Summer sale", "ACTIVE", 3000)
    chat = await new_chat(mclient)
    model.extend([hand("ads_operator"), change("Summer sale", "pause"), reply_step("Ready.", [])])
    await say(mclient, manager_app, chat, "pause the summer sale ad")
    assert gateway.publish_calls == []
    await approve(mclient, manager_app, chat)
    (call,) = gateway.publish_calls
    assert call["tool"] == meta_ads.UPDATE_TOOL
    assert call["arguments"] == {"campaign_id": old["id"], "status": "PAUSED"}


async def test_a_budget_change_replaces_the_old_budget_in_the_limit_check(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel,
    meta: FakeMeta,
) -> None:
    chat = await ready(mclient, manager_app)
    old = meta.add_campaign("Summer sale", "ACTIVE", 3000)
    model.extend([
        hand("ads_operator"), change("summer sale", "budget", 45), reply_step("Ready.", []),
    ])
    await say(mclient, manager_app, chat, "make the summer sale 45 a day")
    await approve(mclient, manager_app, chat)
    (call,) = gateway.publish_calls
    assert call["arguments"] == {"campaign_id": old["id"], "daily_budget": 45}


@pytest.mark.parametrize(
    ("kind", "state", "budget", "says"),
    [("budget", "ACTIVE", 60, "over your daily ad limit"), ("resume", "ACTIVE", 0, "is not paused"),
     ("delete", "ACTIVE", 0, "only a paused campaign"), ("explode", "PAUSED", 0, "change must be")],
)
async def test_unsafe_changes_are_refused(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel, meta: FakeMeta,
    kind: str, state: str, budget: float, says: str,
) -> None:
    chat = await ready(mclient, manager_app)
    meta.add_campaign("Summer sale", state, 3000)
    model.extend([
        hand("ads_operator"), change("Summer sale", kind, budget), reply_step("I can't.", []),
    ])
    await say(mclient, manager_app, chat, "change the summer sale")
    assert says in str(model.calls[2].input)


async def test_results_are_read_and_missing_numbers_are_not_zero(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel, meta: FakeMeta
) -> None:
    chat = await ready(mclient, manager_app)
    meta.insights = [{"campaign_name": "Summer sale", "spend": "12.50", "clicks": "40"}]
    model.extend([
        hand("ads_analyst"),
        [function_call("read_ad_results", {"period": "last_7d", "level": "campaign"}, call_id="i")],
        reply_step("Summer sale got 40 clicks for USD 12.50.", []),
    ])
    await say(mclient, manager_app, chat, "how are my ads doing")
    seen = json.dumps(model.calls[2].input)
    assert "Summer sale (USD): spent 12.50, clicks 40" in seen and "views" not in seen


# ---------- rules ----------
def test_an_unapproved_call_can_never_create_a_running_campaign() -> None:
    create = meta_ads.CREATE_CAMPAIGN_TOOL
    assert draft_call_allowed(create, {"status": "PAUSED"})
    assert not draft_call_allowed(create, {"status": "ACTIVE"})
    assert not draft_call_allowed(create, {})  # Meta's own default is not trusted
    for tool in (meta_ads.STATUS_TOOL, meta_ads.UPDATE_TOOL, meta_ads.DELETE_TOOL, "OTHER"):
        assert not draft_call_allowed(tool, {"status": "PAUSED"})


@pytest.mark.parametrize(
    ("amount", "currency", "minor"), [(20, "USD", 2000), (20.5, "PKR", 2050), (900, "JPY", 900)]
)
def test_money_is_exact_in_both_directions(amount: float, currency: str, minor: int) -> None:
    assert meta_ads.to_minor(amount, currency) == minor
    assert meta_ads.from_minor(minor, currency) == amount


@pytest.mark.parametrize("amount", [0, -5, 20.005, "abc", float("nan"), float("inf")])
def test_bad_budgets_are_refused(amount: Any) -> None:
    with pytest.raises(meta_ads.InvalidAdError):
        meta_ads.to_minor(amount, "USD")


@pytest.mark.parametrize(
    ("text", "number", "found"),
    [("20$ a day", "20", True), ("spend 20.", "20", True), ("120 a day", "20", False),
     ("20.50 a day", "20", False), ("1,500 a day", "1,500", True), ("1,500", "500", False)],
)
def test_a_budget_must_stand_alone_in_the_users_words(text: str, number: str, found: bool) -> None:
    assert meta_ads.mentions_number(text, number) is found


def test_housing_credit_and_job_ads_cannot_target_age_or_gender() -> None:
    audience = {"countries": ["US"], "cities": [], "radius_miles": None, "age_min": 25,
                "age_max": 65, "gender": "all", "interests": []}
    meta_ads.check_audience(audience, "none")
    with pytest.raises(meta_ads.InvalidAdError, match="age or gender"):
        meta_ads.check_audience(audience, "housing")


def test_the_card_can_never_show_another_amount_than_the_one_approved() -> None:
    payload = meta_ads.build_change_payload(
        campaign={"id": "5", "name": "Sale"}, change="budget", old_budget_minor=2000,
        budget_minor=4500, account={"id": "act_1", "name": "Shop", "currency": "USD"},
    )
    assert payload["texts"] == {"budget": "USD 45.00", "old_budget": "USD 20.00"}
    with pytest.raises(meta_ads.InvalidAdError, match="amounts shown"):
        meta_ads.validate_change(payload | {"texts": {"budget": "USD 4.50", "old_budget": "USD 20.00"}})


def test_start_dates_use_the_ad_accounts_timezone() -> None:
    now = datetime(2026, 12, 13, 20, 0, tzinfo=UTC)  # already the 14th in Karachi
    assert start_time("", "Asia/Karachi", now) == now
    assert start_time("2026-12-14", "Asia/Karachi", now) == now
    assert start_time("2026-12-16", "Asia/Karachi", now) == datetime(2026, 12, 15, 19, tzinfo=UTC)
    for bad in ("2026-12-13", "tomorrow"):
        with pytest.raises(AdStop):
            start_time(bad, "Asia/Karachi", now)
    assert re.match(r"\d{4}-", meta_ads.schedule(now, 1)["end"])
