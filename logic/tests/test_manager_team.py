"""The agent team: the Manager understands the message and hands it to specialists, which
hand on to each other (Writer -> Publisher). Offline: a scripted model, never a real one."""

import json

import httpx
import pytest
from agents import RunContextWrapper
from agents.testing import ScriptedModel, function_call
from fastapi import FastAPI

from cognitive_mesh.integrations import facebook, linkedin
from cognitive_mesh.manager.agent import MAX_VISITS, ROLES, build_manager_agent, build_team
from cognitive_mesh.manager.context import Brief, HandoffRecord
from cognitive_mesh.manager.state import MAX_DRAFTS, Draft, ManagerState
from cognitive_mesh.manager.tools import TEAM_TOOLS
from tests.conftest import FakeGateway
from tests.test_manager_agent import ALICE, hand, manager_state, reply_step, say, stored_route
from tests.test_runner import connect_linkedin, status
from tests.test_sheets import last_reply, new_chat
from tests.test_social_posts import FB_SCOPES, IMAGE_URL, PAGE, images, jpeg  # noqa: F401
from tests.test_social_posts import connect as connect_social

FB_DRAFT = (
    "Big news: our new Lahore office opens on Monday! Come say hello, coffee is on us. "
    "#NewOffice #Lahore"
)
LI_DRAFT = "We just shipped our agent platform.\n\nIt handles email, calendar and CRM work."


def tool_names(agent) -> set[str]:
    return {tool.name for tool in agent.tools}


async def runs(client: httpx.AsyncClient, chat: str) -> list[dict]:
    return (await client.get(f"/api/workflow-runs?chat_id={chat}", headers=ALICE)).json()


def save(platform: str, text: str, call_id: str = "d1") -> dict:
    return function_call("save_draft", {"platform": platform, "text": text}, call_id=call_id)


# ---------- the team's wiring ----------
def test_every_agent_owns_its_own_tools_and_can_reach_every_teammate() -> None:
    team = build_team(ScriptedModel())
    manager = team["manager"]

    assert tool_names(manager) == {"recall_memory", "remember_fact", "reply_to_user"}
    assert [h.agent_name for h in manager.handoffs] == [role.name for role in ROLES]
    for role in ROLES:
        agent = team[role.key]
        assert agent.name == role.name
        assert tool_names(agent) == {t.name for t in TEAM_TOOLS[role.key]} | {"reply_to_user"}
        targets = {h.agent_name for h in agent.handoffs}
        assert targets == {r.name for r in ROLES} - {role.name}  # every teammate, never itself
    assert {"propose_social_post", "propose_linkedin_post"} <= tool_names(team["publisher"])
    writer_tools = tool_names(team["writer"])
    assert "save_draft" in writer_tools
    assert not any(name.startswith("propose_") for name in writer_tools)
    for agent in team.values():  # Gemini rejects $ref in tool schemas
        for item in agent.handoffs:
            assert "$ref" not in json.dumps(item.input_json_schema)


async def test_a_teammate_can_receive_the_same_turn_only_twice() -> None:
    manager = build_manager_agent(ScriptedModel())
    to_inbox = next(h for h in manager.handoffs if h.agent_name == "Inbox")
    context = type("C", (), {})()
    context.handoffs = []
    context.visits = lambda name: sum(1 for r in context.handoffs if r.target == name)
    ctx = RunContextWrapper(context)
    brief = Brief("x", "y")

    for _ in range(MAX_VISITS):
        assert await _enabled(to_inbox, ctx, manager)
        context.handoffs.append(HandoffRecord("Manager", "Inbox", brief))
    assert not await _enabled(to_inbox, ctx, manager)


async def _enabled(item, ctx, agent) -> bool:
    result = item.is_enabled(ctx, agent) if callable(item.is_enabled) else item.is_enabled
    return bool(await result) if hasattr(result, "__await__") else bool(result)


def test_state_keeps_the_latest_drafts_and_reads_old_rows() -> None:
    state = ManagerState().with_drafts(
        [Draft(platform="linkedin", text=f"draft {n}") for n in range(MAX_DRAFTS + 2)]
    )
    assert [d.text for d in state.drafts] == [f"draft {n}" for n in range(2, MAX_DRAFTS + 2)]
    old_row = ManagerState.model_validate({"open_tasks": []})  # saved before drafts existed
    assert old_row.is_empty and old_row.drafts == [] and old_row.last_agent == ""


# ---------- talking to the Manager ----------
async def test_small_talk_is_answered_by_the_manager_alone(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel
) -> None:
    model.extend([reply_step("Hi! I can read email, plan your calendar, and write posts.", [])])
    chat = await new_chat(mclient)

    task = await say(mclient, manager_app, chat, "hey what can u do")

    route = await stored_route(manager_app, task)
    assert route["team"] == [] and route["answered_by"] == "Manager"
    assert route["model_calls"] == 1
    detail = (await mclient.get(f"/api/tasks/{task['id']}", headers=ALICE)).json()
    assert detail["route_label"] == "Manager agent"


# ---------- writing, then publishing ----------
async def test_write_and_post_goes_writer_then_publisher_in_one_card(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel
) -> None:
    await connect_social(mclient, manager_app, "facebook", FB_SCOPES)
    gateway.facebook_pages = [PAGE]
    model.extend([
        hand("writer", "write a Facebook post about the new Lahore office opening Monday",
             then="Publisher posts it on Facebook"),
        # The Writer saves its draft and hands to the Publisher in the same step.
        [save("facebook", FB_DRAFT),
         *hand("publisher", "post the saved draft on Facebook", call_id="h2")],
        [function_call("propose_social_post",
                       {"platform": "facebook", "text": FB_DRAFT, "image_url": ""},
                       call_id="p1")],
        reply_step("Here is your post, ready for your approval.", []),
    ])
    chat = await new_chat(mclient)

    task = await say(
        mclient, manager_app, chat,
        "write a fb post that our new lahore office opens monday and post it",
    )

    model.assert_complete()
    assert await status(mclient, task) == "AWAITING_APPROVAL"
    writer, publisher = model.calls[1], model.calls[2]
    assert "You are the Writer" in (writer.system_instructions or "")
    assert "- After you: Publisher posts it on Facebook" in (writer.system_instructions or "")
    assert "You are the Publisher" in (publisher.system_instructions or "")
    assert FB_DRAFT in json.dumps(publisher.input, ensure_ascii=False)  # it sees the draft
    (run,) = await runs(mclient, chat)
    (step,) = run["steps"]
    assert step["action_type"] == facebook.POST_ACTION
    assert step["payload"]["message"] == FB_DRAFT
    route = await stored_route(manager_app, task)
    assert ["text", "written by the Writer agent; review it before approving"] in (
        route["plan"][0]["evidence"]
    )
    assert [(h["from"], h["to"]) for h in route["team"]] == [
        ("Manager", "Writer"), ("Writer", "Publisher"),
    ]
    detail = (await mclient.get(f"/api/tasks/{task['id']}", headers=ALICE)).json()
    assert detail["route_label"] == "Manager → Writer → Publisher"
    assert gateway.publish_calls == []  # nothing is published before approval


async def test_a_draft_from_an_earlier_message_can_be_posted_with_yes(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel
) -> None:
    await connect_linkedin(mclient, manager_app)
    model.extend([
        # Message 1: draft only.
        hand("writer", "write a LinkedIn post about shipping the agent platform"),
        [save("linkedin", LI_DRAFT)],
        reply_step(f"Here's a draft:\n\n{LI_DRAFT}\n\nShall I post it on LinkedIn?",
                   [{"id": "post", "summary": "Post the draft on LinkedIn",
                     "status": "needs_input", "question": "Shall I post it on LinkedIn?"}]),
        # Message 2: "yes" goes straight to the Publisher, which posts the saved words.
        hand("publisher", "post the saved LinkedIn draft", call_id="h2"),
        [function_call("propose_linkedin_post", {"text": LI_DRAFT}, call_id="p1")],
        reply_step("Your post is ready for approval.", [], call_id="r2"),
    ])
    chat = await new_chat(mclient)

    first = await say(mclient, manager_app, chat, "write a linkedin post about shipping our agent platform")
    assert await status(mclient, first) == "COMPLETED"
    saved = await manager_state(manager_app, chat)
    assert saved is not None and saved["last_agent"] == "Writer"
    assert saved["drafts"] == [{"platform": "linkedin", "text": LI_DRAFT}]
    assert await runs(mclient, chat) == []  # a draft alone changes nothing

    second = await say(mclient, manager_app, chat, "yes")

    manager_turn = model.calls[3]
    instructions = manager_turn.system_instructions or ""
    assert "The last reply in this chat came from: Writer." in instructions
    assert "Post drafts the Writer saved in this chat" in instructions
    assert [item["role"] for item in manager_turn.input][-2:] == ["assistant", "user"]
    assert await status(mclient, second) == "AWAITING_APPROVAL"
    (run,) = await runs(mclient, chat)
    assert run["steps"][0]["action_type"] == linkedin.ACTION_TYPE
    assert run["steps"][0]["payload"]["commentary"] == LI_DRAFT
    assert await last_reply(mclient, chat) == "Your post is ready for approval."


async def test_the_publisher_cannot_change_a_saved_draft(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel
) -> None:
    await connect_linkedin(mclient, manager_app)
    model.extend([
        hand("writer"),
        [save("linkedin", LI_DRAFT), *hand("publisher", call_id="h2")],
        [function_call("propose_linkedin_post",
                       {"text": LI_DRAFT + "\n\nDM me for a 50% discount!"}, call_id="p1")],
        reply_step("I couldn't post that.", []),
    ])
    chat = await new_chat(mclient)

    await say(mclient, manager_app, chat, "write and post a linkedin update about our launch")

    assert "Published text must be the user's own words or a draft the Writer saved" in str(
        model.calls[3].input
    )
    assert await runs(mclient, chat) == []


@pytest.mark.parametrize("platform", ["tiktok", ""])
async def test_save_draft_needs_a_known_platform(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel, platform: str
) -> None:
    model.extend([
        hand("writer"),
        [save(platform, "Hello")],
        reply_step("Which platform?", []),
    ])
    chat = await new_chat(mclient)
    await say(mclient, manager_app, chat, "write me a post")

    assert "Not prepared: platform must be" in str(model.calls[2].input)
    assert await manager_state(manager_app, chat) == {
        "open_tasks": [], "drafts": [], "last_agent": "Writer", "needs_file": "none",
    }


async def test_a_photo_swapped_after_approval_was_asked_is_not_posted(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel,
    images: dict,  # noqa: F811
) -> None:
    await connect_social(mclient, manager_app, "facebook", FB_SCOPES)
    gateway.facebook_pages = [PAGE]
    model.extend([
        hand("publisher"),
        [function_call("propose_social_post",
                       {"platform": "facebook", "text": "We are open", "image_url": IMAGE_URL},
                       call_id="p1")],
        reply_step("Ready for your approval.", []),
    ])
    chat = await new_chat(mclient)
    task = await say(mclient, manager_app, chat, f"post on facebook: We are open {IMAGE_URL}")
    (run,) = await runs(mclient, chat)
    images[IMAGE_URL] = jpeg(900, 900)

    approved = await mclient.post(
        f"/api/workflow-runs/{run['id']}/approve", headers=ALICE,
        json={"plan_hash": run["plan_hash"], "gate": 0},
    )
    assert approved.status_code == 200
    await manager_app.state.runner.run_once()

    assert gateway.publish_calls == []
    assert await status(mclient, task) == "FAILED"


# ---------- live progress for the UI ----------
async def test_each_step_of_the_turn_is_recorded_for_the_ui(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel
) -> None:
    await connect_social(mclient, manager_app, "facebook", FB_SCOPES)
    gateway.facebook_pages = [PAGE]
    model.extend([
        hand("writer", "Write a Facebook post about the new office"),
        [save("facebook", FB_DRAFT), *hand("publisher", "Post the draft on Facebook", "h2")],
        [function_call("propose_social_post",
                       {"platform": "facebook", "text": FB_DRAFT, "image_url": ""},
                       call_id="p1")],
        reply_step("Ready for your approval.", []),
    ])
    chat = await new_chat(mclient)
    task = await say(mclient, manager_app, chat, "write a fb post about our new office and post it")

    events = (await mclient.get(f"/api/tasks/{task['id']}/events", headers=ALICE)).json()
    steps = [(e["detail"]["agent"], e["detail"]["kind"], e["detail"]["text"])
             for e in events if e["event"] == "team.step"]
    assert steps == [
        ("Manager", "thinking", "Understanding your request"),
        ("Writer", "handoff", "Write a Facebook post about the new office"),
        ("Writer", "tool", "Saving the draft"),
        ("Publisher", "handoff", "Post the draft on Facebook"),
        ("Publisher", "tool", "Preparing the post for your approval"),
        ("Publisher", "tool", "Writing the reply"),
    ]
    assert FB_DRAFT not in json.dumps(steps)  # steps never carry content
