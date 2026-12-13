from datetime import UTC, date, datetime

import httpx
from fastapi import FastAPI

from cognitive_mesh.services.dashboard import day_series, post_account, post_image, post_text
from tests.conftest import FakeGateway, auth_headers
from tests.test_graph_approval import approvals_for, approve
from tests.test_social_posts import FB_SCOPES, PAGE, connect, say

ALICE = auth_headers("user_alice")


async def summary(client: httpx.AsyncClient, who: dict[str, str] = ALICE) -> dict:
    res = await client.get("/api/dashboard/summary", headers=who)
    assert res.status_code == 200
    return res.json()


async def test_empty_workspace_has_zeros_and_fourteen_days(client: httpx.AsyncClient) -> None:
    data = await summary(client)
    assert (data["posts_published"], data["actions_done"], data["tasks_done"], data["waiting"]) == (
        0, 0, 0, 0,
    )
    assert len(data["days"]) == 14 and data["posts"] == [] and data["team"] == []
    assert data["days"][-1]["date"] == datetime.now(UTC).date().isoformat()


async def test_published_post_shows_up_and_stays_private(
    client: httpx.AsyncClient, app: FastAPI, gateway: FakeGateway
) -> None:
    await connect(client, app, "facebook", FB_SCOPES)
    gateway.facebook_pages = [PAGE]
    gateway.publish_response = {"id": "1234567890_555"}
    task, _reply = await say(client, app, "Post on Facebook: We're open on Saturday")

    waiting = await summary(client)
    assert waiting["waiting"] == 1 and waiting["posts"] == []

    await approve(client, (await approvals_for(client, task))[0])
    await app.state.runner.run_once()

    data = await summary(client)
    assert data["waiting"] == 0
    assert (data["posts_published"], data["actions_done"], data["tasks_done"]) == (1, 1, 1)
    assert data["days"][-1]["social"] == 1
    [post] = data["posts"]
    assert post["platform"] == "facebook" and post["status"] == "PUBLISHED"
    assert post["text"] == "We're open on Saturday"
    assert post["account"] == "Cognitive Mesh Services"
    assert post["task_id"] == task["id"] and post["chat_id"] == task["chat_id"]

    other = await summary(client, auth_headers("user_bob"))
    assert other["posts"] == [] and other["actions_done"] == 0


def test_day_series_counts_by_area_and_drops_old_rows() -> None:
    today = date(2026, 12, 12)
    rows = [
        ("instagram", datetime(2026, 12, 12, 9)),  # naive UTC, as SQLite returns it
        ("gmail", datetime(2026, 12, 12, 10, tzinfo=UTC)),
        ("hubspot", datetime(2026, 12, 11, 23, tzinfo=UTC)),
        ("gmail", datetime(2026, 11, 1, tzinfo=UTC)),  # too old
        ("unknown", datetime(2026, 12, 12, tzinfo=UTC)),
    ]
    series = day_series(rows, today)
    assert len(series) == 14 and series[0]["date"] == "2026-11-29"
    assert series[-1] == {
        "date": "2026-12-12", "social": 1, "email": 1, "crm": 0, "calendar": 0, "sheets": 0,
        "notion": 0,
    }
    assert series[-2]["crm"] == 1


def test_post_fields_from_each_platform() -> None:
    assert post_text({"commentary": "LinkedIn  words"}) == "LinkedIn words"
    assert post_text({"caption": "IG"}) == "IG" and post_text({}) == ""
    assert len(post_text({"message": "x" * 500})) == 280
    assert post_image({"image": {"url": "https://cdn.example.com/a.jpg"}}) == "https://cdn.example.com/a.jpg"
    assert post_image({"image": {"url": "http://insecure.example.com/a.jpg"}}) is None
    assert post_account({"account": {"username": "shop"}}) == "@shop"
    assert post_account({"page": {"name": "My Page"}}) == "My Page"
