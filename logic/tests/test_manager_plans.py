"""Phase 2: the Manager proposes changes, the user approves ONE card, and the result is posted.

Offline with a scripted model. The main test is the user's failed request from 2026-12-06:
read the latest email, add it to a sheet, and mark a day as vacation.
"""

import uuid

import httpx
from agents.testing import ScriptedModel, function_call
from fastapi import FastAPI
from sqlalchemy import select

from cognitive_mesh.integrations import google_calendar as gcal
from cognitive_mesh.integrations import google_sheets as gs
from cognitive_mesh.manager.plan import PLAYBOOK
from cognitive_mesh.models import WorkflowRun
from tests.conftest import FakeGateway
from tests.test_calendar import CREATED as EVENT_CREATED
from tests.test_calendar import connect_calendar
from tests.test_gmail import MESSAGE, connect_gmail
from tests.test_manager_agent import (
    ALICE,
    FAILED_REQUEST,
    hand,
    manager_state,
    reply_step,
    say,
    stored_route,
)
from tests.test_runner import status
from tests.test_sheets import APPENDED, SHEET_ID, connect_sheets, last_reply, new_chat

VACATION_DAY = "2099-12-24"
INBOX_LOG = {"id": SHEET_ID, "name": "Inbox log"}
EMAIL_ROW = [MESSAGE["sender"], MESSAGE["subject"], MESSAGE["messageTimestamp"]]
READY = "I prepared two changes: the email as a row in Inbox log, and a vacation day. Review the card."
WAITING = [
    {"id": "email_to_sheet", "summary": "Add the latest email to Inbox log",
     "status": "waiting_for_approval", "question": ""},
    {"id": "vacation", "summary": "Mark 24 December as vacation",
     "status": "waiting_for_approval", "question": ""},
]


def _vacation_call(call_id: str = "p1") -> dict:
    return function_call(
        "propose_calendar_event",
        {"title": "Vacation", "date": VACATION_DAY, "all_day": True, "start_time": "",
         "end_time": ""},
        call_id=call_id,
    )


def _row_call(rows: list[list[str]], call_id: str = "p2") -> dict:
    return function_call(
        "propose_sheet_rows", {"spreadsheet": "Inbox log", "tab": "", "rows": rows},
        call_id=call_id,
    )


async def _connect_all(client: httpx.AsyncClient, app: FastAPI, gateway: FakeGateway) -> None:
    await connect_gmail(client, app)
    await connect_calendar(client, app)
    await connect_sheets(client, app)
    gateway.gmail_messages = [MESSAGE]
    gateway.sheets = [INBOX_LOG]


async def _runs(client: httpx.AsyncClient, chat: str) -> list[dict]:
    response = await client.get(f"/api/workflow-runs?chat_id={chat}", headers=ALICE)
    assert response.status_code == 200
    return response.json()


async def _plan_three_tasks(
    client: httpx.AsyncClient, app: FastAPI, gateway: FakeGateway, model: ScriptedModel
) -> tuple[str, dict, dict]:
    await _connect_all(client, app, gateway)
    model.extend([
        hand("inbox", "read the latest email",
             then="Calendar marks the 24th; Sheets adds the email"),
        # Each specialist does its part and hands on in the same step.
        [function_call("read_emails", {"search": "in:inbox", "count": 1}, call_id="c1"),
         *hand("calendar", "mark 24 December as vacation", call_id="h2")],
        [_vacation_call(), *hand("sheets", "add the email to Inbox log", call_id="h3")],
        [_row_call([EMAIL_ROW])],
        reply_step(READY, WAITING),
    ])
    chat = await new_chat(client)
    task = await say(client, app, chat, FAILED_REQUEST)
    runs = await _runs(client, chat)
    assert len(runs) == 1
    return chat, task, runs[0]


# ---------- the failed request, end to end ----------
async def test_three_tasks_become_one_card_and_run_after_approval(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel
) -> None:
    chat, task, run = await _plan_three_tasks(mclient, manager_app, gateway, model)

    model.assert_complete()
    assert await status(mclient, task) == "AWAITING_APPROVAL"
    assert await last_reply(mclient, chat) == READY
    assert gateway.publish_calls == []  # nothing runs before approval
    assert run["playbook"] == PLAYBOOK and run["status"] == "AWAITING_APPROVAL"
    assert run["task_id"] == task["id"] and run["chat_id"] == chat
    assert [s["action_type"] for s in run["steps"]] == [gcal.CREATE_ACTION, gs.APPEND_ACTION]
    assert {s["gate"] for s in run["steps"]} == {0}
    vacation, row = run["steps"]
    assert vacation["payload"]["event"]["title"] == "Vacation"
    assert vacation["payload"]["event"]["all_day"] is True
    assert vacation["payload"]["event"]["start"] == VACATION_DAY
    assert row["payload"]["spreadsheet"] == {"id": SHEET_ID, "name": "Inbox log", "tab": "Sheet1"}
    assert row["payload"]["rows"] == [EMAIL_ROW]  # the real email values, read before approval
    route = await stored_route(manager_app, task)
    assert route["run_id"] == run["id"]
    assert ["rows", "Gmail: in:inbox"] in route["plan"][1]["evidence"]

    gateway.publish_responses = [EVENT_CREATED, APPENDED]
    approved = await mclient.post(
        f"/api/workflow-runs/{run['id']}/approve", headers=ALICE,
        json={"plan_hash": run["plan_hash"], "gate": 0},
    )
    assert approved.status_code == 200
    await manager_app.state.runner.run_once()

    assert [c["tool"] for c in gateway.publish_calls] == [
        "GOOGLECALENDAR_CREATE_EVENT", "GOOGLESHEETS_SPREADSHEETS_VALUES_APPEND",
    ]
    assert gateway.publish_calls[1]["arguments"]["values"] == [EMAIL_ROW]
    assert await status(mclient, task) == "COMPLETED"
    reply = await last_reply(mclient, chat)
    assert reply.startswith("Done. Everything you approved has been completed:")
    assert "- Done: Create all-day: Vacation on 2099-12-24" in reply
    assert "- Done: Add 1 row(s) to Inbox log" in reply
    settled = await manager_state(manager_app, chat)
    assert settled is not None and settled["open_tasks"] == []  # the approved tasks are settled
    assert settled["last_agent"] == "Sheets"

    await manager_app.state.runner.run_once()  # reported once, never twice
    assert await last_reply(mclient, chat) == reply


async def test_rejecting_the_card_changes_nothing(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel
) -> None:
    chat, task, run = await _plan_three_tasks(mclient, manager_app, gateway, model)

    rejected = await mclient.post(
        f"/api/workflow-runs/{run['id']}/reject", headers=ALICE, json={}
    )
    assert rejected.status_code == 200
    await manager_app.state.runner.run_once()

    assert gateway.publish_calls == []
    assert await status(mclient, task) == "REJECTED"
    assert await last_reply(mclient, chat) == "Okay, you rejected the plan. Nothing was changed."


async def test_cancelling_the_task_cancels_its_run(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel
) -> None:
    _chat, task, run = await _plan_three_tasks(mclient, manager_app, gateway, model)

    cancelled = await mclient.post(f"/api/tasks/{task['id']}/cancel", headers=ALICE)
    assert cancelled.status_code == 200
    await manager_app.state.runner.run_once()
    await manager_app.state.runner.run_once()

    async with manager_app.state.db.sessionmaker() as s:
        row = await s.get(WorkflowRun, uuid.UUID(run["id"]))
        assert row is not None and row.status == "CANCELLED" and row.reported_at is not None
    approve = await mclient.post(
        f"/api/workflow-runs/{run['id']}/approve", headers=ALICE,
        json={"plan_hash": run["plan_hash"], "gate": 0},
    )
    assert approve.status_code == 409
    assert gateway.publish_calls == []
    assert await status(mclient, task) == "CANCELLED"


# ---------- safety ----------
async def test_an_invented_cell_is_not_proposed(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel
) -> None:
    await _connect_all(mclient, manager_app, gateway)
    model.extend([
        hand("inbox"),
        [function_call("read_emails", {"search": "in:inbox", "count": 1}, call_id="c1"),
         *hand("sheets", call_id="h2")],
        [_row_call([["Boss wants the Q4 plan soon"]])],  # a paraphrase, not the email's words
        reply_step("I couldn't add a summary that isn't in the email.", []),
    ])
    chat = await new_chat(mclient)

    task = await say(mclient, manager_app, chat, "put my latest email in Inbox log")

    told = str(model.calls[3].input)
    assert "Not prepared: cell 'Boss wants the Q4 plan soon' does not appear" in told
    assert await _runs(mclient, chat) == []
    assert await status(mclient, task) == "COMPLETED"


async def test_a_past_date_is_refused_by_the_calendar_service(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel
) -> None:
    await connect_calendar(mclient, manager_app)
    model.extend([
        hand("calendar"),
        [function_call(
            "propose_calendar_event",
            {"title": "Vacation", "date": "2001-01-01", "all_day": True, "start_time": "",
             "end_time": ""},
            call_id="p1",
        )],
        reply_step("That date has passed. Which date did you mean?", []),
    ])
    chat = await new_chat(mclient)

    await say(mclient, manager_app, chat, "mark 1 jan 2001 as vacation")

    assert "Not prepared: That date has already passed" in str(model.calls[2].input)
    assert await _runs(mclient, chat) == []


async def test_proposing_the_same_change_twice_makes_one_step(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel
) -> None:
    await connect_calendar(mclient, manager_app)
    model.extend([
        hand("calendar"),
        [_vacation_call("p1"), _vacation_call("p2")],
        reply_step(READY, WAITING[1:]),
    ])
    chat = await new_chat(mclient)

    await say(mclient, manager_app, chat, "mark 24 december 2099 as vacation")

    runs = await _runs(mclient, chat)
    assert len(runs) == 1 and len(runs[0]["steps"]) == 1


async def test_a_retry_after_rejection_plans_again(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel
) -> None:
    chat, task, run = await _plan_three_tasks(mclient, manager_app, gateway, model)
    await mclient.post(f"/api/workflow-runs/{run['id']}/reject", headers=ALICE, json={})
    await manager_app.state.runner.run_once()
    model.extend([hand("calendar"), [_vacation_call()], reply_step(READY, WAITING[1:])])

    retried = await mclient.post(f"/api/tasks/{task['id']}/retry", headers=ALICE)
    assert retried.status_code == 200
    await manager_app.state.runner.run_once()

    runs = await _runs(mclient, chat)
    assert len(runs) == 2 and runs[0]["status"] == "AWAITING_APPROVAL"  # newest first
    assert await status(mclient, task) == "AWAITING_APPROVAL"
    async with manager_app.state.db.sessionmaker() as s:
        linked = list(await s.scalars(select(WorkflowRun.id).where(
            WorkflowRun.task_id == uuid.UUID(task["id"])
        )))
    assert len(linked) == 2
