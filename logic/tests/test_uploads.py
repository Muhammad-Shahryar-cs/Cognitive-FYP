"""Pictures and videos added in chat: checked, private, and used exactly as approved. Offline."""

import io
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from agents.testing import ScriptedModel, function_call
from fastapi import FastAPI
from PIL import Image
from sqlalchemy import select

from cognitive_mesh.integrations import facebook, instagram, media, meta_ads
from cognitive_mesh.manager.front_door import FILES_NOT_USED
from cognitive_mesh.models import Upload
from tests.conftest import FakeGateway, auth_headers
from tests.test_manager_agent import ALICE, hand, manager_state, reply_step
from tests.test_meta_ads import (  # noqa: F401
    AD_TEXT,
    SITE,
    FakeMeta,
    build,
    find_city,
    meta,
    ready,
    save_ad,
    save_plan,
)
from tests.test_runner import status
from tests.test_sheets import last_reply, new_chat
from tests.test_social_posts import FB_SCOPES, IG_SCOPES, PAGE, connect

BOB = auth_headers("user_bob")
MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64
GPS_IFD = 0x8825


def picture(
    kind: str = "JPEG", size: tuple[int, int] = (1080, 1080), mode: str = "RGB", **save: Any
) -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, (200, 30, 30, 0) if mode == "RGBA" else (200, 30, 30)).save(
        out, format=kind, **save
    )
    return out.getvalue()


async def add(
    client: httpx.AsyncClient, data: bytes, name: str = "coat.jpg", headers: dict = ALICE
) -> httpx.Response:
    return await client.post(f"/api/uploads?filename={name}", headers=headers, content=data)


async def send(
    client: httpx.AsyncClient, app: FastAPI, chat: str, text: str, *files: dict
) -> dict:
    response = await client.post(
        f"/api/chats/{chat}/tasks", headers=ALICE,
        json={"request": text, "upload_ids": [f["id"] for f in files]},
    )
    assert response.status_code == 201, response.text
    await app.state.runner.run_once()
    return response.json()


def link(file: dict) -> str:
    return f"{media.UPLOAD_PREFIX}{file['id']}"


def post(platform: str, text: str, url: str, call_id: str = "p1") -> dict:
    return function_call(
        "propose_social_post", {"platform": platform, "text": text, "image_url": url},
        call_id=call_id,
    )


async def detail(client: httpx.AsyncClient, chat: str) -> dict:
    return (await client.get(f"/api/chats/{chat}", headers=ALICE)).json()


async def approve(client: httpx.AsyncClient, app: FastAPI, chat: str) -> None:
    (run,) = (await client.get(f"/api/workflow-runs?chat_id={chat}", headers=ALICE)).json()
    response = await client.post(
        f"/api/workflow-runs/{run['id']}/approve", headers=ALICE,
        json={"plan_hash": run["plan_hash"], "gate": 0},
    )
    assert response.status_code == 200, response.text
    await app.state.runner.run_once()


async def stored_path(app: FastAPI, file: dict) -> Path:
    async with app.state.db.sessionmaker() as s:
        path = await s.scalar(select(Upload.path).where(Upload.id == uuid.UUID(file["id"])))
    return Path(path)


# ---------- adding files ----------
async def test_a_picture_becomes_a_clean_upright_jpeg(client: httpx.AsyncClient) -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # rotated by the phone
    exif.get_ifd(GPS_IFD)[1] = "N"  # where it was taken
    added = await add(client, picture(size=(4000, 3000), exif=exif))
    assert added.status_code == 201, added.text
    assert (added.json()["kind"], added.json()["width"], added.json()["height"]) == (
        "image", 1536, 2048,
    )

    file = await client.get(f"/api/uploads/{added.json()['id']}/file", headers=ALICE)
    assert file.headers["content-type"] == "image/jpeg"
    assert file.headers["x-content-type-options"] == "nosniff"
    with Image.open(io.BytesIO(file.content)) as saved:
        assert saved.size == (1536, 2048)
        assert not saved.getexif()


async def test_a_transparent_png_gets_a_white_background(client: httpx.AsyncClient) -> None:
    added = (await add(client, picture("PNG", mode="RGBA"), "logo.png")).json()
    file = await client.get(f"/api/uploads/{added['id']}/file", headers=ALICE)
    with Image.open(io.BytesIO(file.content)) as saved:
        assert saved.format == "JPEG"
        assert min(saved.getpixel((5, 5))) > 250


@pytest.mark.parametrize(
    ("data", "says"),
    [
        (b"", "empty"),
        (b"<html><script>alert(1)</script></html>", "couldn't read that file"),
        (b"\xff\xd8 not really a jpeg at all", "couldn't read that file"),
        (b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic", "HEIC"),
        (picture("GIF"), "JPEG, PNG or WebP"),
    ],
)
async def test_other_files_are_refused_whatever_they_are_called(
    client: httpx.AsyncClient, data: bytes, says: str
) -> None:
    refused = await add(client, data, "photo.jpg")
    assert refused.status_code == 422
    assert says in refused.json()["detail"]


async def test_a_file_over_the_limit_is_refused(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("cognitive_mesh.services.uploads.MAX_VIDEO_BYTES", 50)
    refused = await add(client, MP4, "clip.mp4")
    assert refused.status_code == 422 and "at most" in refused.json()["detail"]


async def test_a_file_belongs_to_one_workspace_and_one_message(client: httpx.AsyncClient) -> None:
    assert (await client.post("/api/uploads", content=picture())).status_code == 401
    file = (await add(client, picture())).json()
    assert (await client.get(f"/api/uploads/{file['id']}/file", headers=BOB)).status_code == 404
    assert (await client.delete(f"/api/uploads/{file['id']}", headers=BOB)).status_code == 404

    bobs_chat = (await client.post("/api/chats", headers=BOB, json={})).json()["id"]
    body = {"request": "post this", "upload_ids": [file["id"]]}
    stolen = await client.post(f"/api/chats/{bobs_chat}/tasks", headers=BOB, json=body)
    assert stolen.status_code == 409
    assert (await client.get(f"/api/chats/{bobs_chat}/tasks", headers=BOB)).status_code != 200
    bobs = (await client.get(f"/api/chats/{bobs_chat}", headers=BOB)).json()
    assert bobs["tasks"] == [] and bobs["messages"] == []  # nothing half-saved

    chat = await new_chat(client)
    assert (
        await client.post(f"/api/chats/{chat}/tasks", headers=ALICE, json=body)
    ).status_code == 201
    again = await client.post(f"/api/chats/{chat}/tasks", headers=ALICE, json=body)
    assert again.status_code == 409
    assert (await client.delete(f"/api/uploads/{file['id']}", headers=ALICE)).status_code == 409
    (message,) = (await detail(client, chat))["messages"]
    assert [a["filename"] for a in message["attachments"]] == ["coat.jpg"]


async def test_a_file_taken_back_before_sending_is_deleted(
    client: httpx.AsyncClient, app: FastAPI
) -> None:
    file = (await add(client, picture())).json()
    path = await stored_path(app, file)
    assert path.is_file()
    assert (await client.delete(f"/api/uploads/{file['id']}", headers=ALICE)).status_code == 204
    assert not path.exists()


# ---------- asking for a file, then posting it ----------
async def test_the_chat_asks_for_a_picture_then_posts_it_where_the_user_said(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel
) -> None:
    await connect(mclient, manager_app, "instagram", IG_SCOPES)
    await connect(mclient, manager_app, "facebook", FB_SCOPES)
    gateway.facebook_pages = [PAGE]
    ask = {"id": "post", "summary": "Post about the coats", "status": "needs_input",
           "question": "Which picture should I use?", "needs_file": "image_or_video"}
    model.extend([hand("publisher"), reply_step("Add the picture you want to post.", [ask])])
    chat = await new_chat(mclient)

    await send(mclient, manager_app, chat, "post on instagram and facebook: Warm coats are here")
    assert (await detail(mclient, chat))["needs_file"] == "image_or_video"

    file = (await add(mclient, picture())).json()
    model.extend([
        hand("publisher", call_id="h2"),
        [post("instagram", "Warm coats are here", link(file)),
         post("facebook", "Warm coats are here", link(file), "p2")],
        reply_step("Both posts are ready for your approval.", [], "r2"),
    ])
    task = await send(mclient, manager_app, chat, "Use this picture.", file)

    model.assert_complete()
    seen = str(model.calls[2].input)
    assert "The user attached a picture" in seen and link(file) in seen
    assert (await detail(mclient, chat))["needs_file"] == "none"
    assert await status(mclient, task) == "AWAITING_APPROVAL"
    assert gateway.shared == []  # the file is still private

    gateway.publish_responses = [{"id": "111"}, {"id": "222"}, {"id": "333", "post_id": "1_333"}]
    await approve(mclient, manager_app, chat)

    container, published, photo = gateway.publish_calls
    assert container["tool"] == instagram.CONTAINER_TOOL
    assert published["tool"] == instagram.PUBLISH_TOOL
    assert photo["tool"] == facebook.PHOTO_TOOL
    assert container["arguments"]["image_url"].startswith("https://files.composio.example/1/")
    assert photo["arguments"]["url"].startswith("https://files.composio.example/2/")
    saved = (await stored_path(manager_app, file)).read_bytes()
    assert [s["content"] for s in gateway.shared] == [saved, saved]
    assert await status(mclient, task) == "COMPLETED"


async def test_a_tool_that_needs_a_file_opens_the_place_to_add_it(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel
) -> None:
    await connect(mclient, manager_app, "instagram", IG_SCOPES)
    model.extend([
        hand("publisher"), [post("instagram", "Warm coats", "")],
        reply_step("Please add a picture.", []),  # forgot to set needs_file
    ])
    chat = await new_chat(mclient)
    await send(mclient, manager_app, chat, "post on instagram: Warm coats")
    assert (await detail(mclient, chat))["needs_file"] == "image_or_video"


async def test_a_video_goes_to_facebook_and_instagram(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel
) -> None:
    await connect(mclient, manager_app, "instagram", IG_SCOPES)
    await connect(mclient, manager_app, "facebook", FB_SCOPES)
    gateway.facebook_pages = [PAGE]
    file = (await add(mclient, MP4, "clip.mp4")).json()
    assert file["kind"] == "video"
    model.extend([
        hand("publisher"),
        [post("facebook", "Our new shop", link(file)),
         post("instagram", "Our new shop", link(file), "p2")],
        reply_step("Ready.", []),
    ])
    chat = await new_chat(mclient)
    await send(mclient, manager_app, chat, "post this video on fb and insta: Our new shop", file)
    gateway.publish_responses = [{"id": "555"}, {"id": "111"}, {"id": "222"}]
    await approve(mclient, manager_app, chat)

    video, container, published = gateway.publish_calls
    assert video["tool"] == facebook.VIDEO_TOOL
    assert video["arguments"]["description"] == "Our new shop"
    assert video["arguments"]["file_url"].startswith("https://files.composio.example/")
    assert container["arguments"]["media_type"] == "REELS"
    assert container["arguments"]["video_url"].startswith("https://files.composio.example/")
    assert published["arguments"]["max_wait_seconds"] == instagram.VIDEO_WAIT_SECONDS


@pytest.mark.parametrize("damage", ["changed", "missing", "link_fails"])
async def test_a_changed_or_missing_file_is_never_posted(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel,
    monkeypatch: pytest.MonkeyPatch, damage: str,
) -> None:
    await connect(mclient, manager_app, "facebook", FB_SCOPES)
    gateway.facebook_pages = [PAGE]
    file = (await add(mclient, picture())).json()
    model.extend([
        hand("publisher"), [post("facebook", "Hello", link(file))], reply_step("Ready.", []),
    ])
    chat = await new_chat(mclient)
    task = await send(mclient, manager_app, chat, "post on facebook: Hello", file)
    path = await stored_path(manager_app, file)
    if damage == "changed":
        path.write_bytes(picture(size=(500, 500)))
    elif damage == "missing":
        path.unlink()
    else:
        async def broken(**_kwargs: Any) -> str:
            raise RuntimeError("storage down")

        monkeypatch.setattr(gateway, "share_file", broken)
    await approve(mclient, manager_app, chat)

    assert gateway.publish_calls == []
    assert await status(mclient, task) == "FAILED"


async def test_an_agent_cannot_use_another_workspaces_file(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel
) -> None:
    await connect(mclient, manager_app, "facebook", FB_SCOPES)
    gateway.facebook_pages = [PAGE]
    bobs = (await add(mclient, picture(), headers=BOB)).json()
    model.extend([
        hand("publisher"), [post("facebook", "Hello", link(bobs))], reply_step("Sorry.", []),
    ])
    chat = await new_chat(mclient)
    # Alice even types the reference herself.
    await send(mclient, manager_app, chat, f"post on facebook: Hello {link(bobs)}")
    assert "no longer available" in str(model.calls[2].input)
    assert (await mclient.get(f"/api/workflow-runs?chat_id={chat}", headers=ALICE)).json() == []


async def test_files_are_never_dropped_silently_when_the_team_is_unavailable(
    client: httpx.AsyncClient, app: FastAPI, gateway: FakeGateway
) -> None:
    await connect(client, app, "facebook", FB_SCOPES)
    gateway.facebook_pages = [PAGE]
    file = (await add(client, picture())).json()
    chat = await new_chat(client)
    task = await send(client, app, chat, "post on facebook: Hello", file)
    assert await status(client, task) != "AWAITING_APPROVAL"
    assert await last_reply(client, chat) == FILES_NOT_USED


async def test_files_are_never_dropped_silently_when_the_model_fails(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway
) -> None:
    await connect(mclient, manager_app, "facebook", FB_SCOPES)
    gateway.facebook_pages = [PAGE]
    file = (await add(mclient, picture())).json()
    chat = await new_chat(mclient)
    task = await send(mclient, manager_app, chat, "post on facebook: Hello", file)
    assert await status(mclient, task) != "AWAITING_APPROVAL"
    assert await last_reply(mclient, chat) == FILES_NOT_USED


# ---------- ads ----------
async def test_an_uploaded_picture_is_used_in_the_ad(
    mclient: httpx.AsyncClient, manager_app: FastAPI, gateway: FakeGateway, model: ScriptedModel,
    meta: FakeMeta,  # noqa: F811
) -> None:
    chat = await ready(mclient, manager_app)
    file = (await add(mclient, picture())).json()
    model.extend([
        hand("ad_designer"),
        [save_ad(image_url=link(file)), *hand("campaign_planner", call_id="h2")],
        find_city(), [save_plan(), *hand("ads_operator", call_id="h3")], build(),
        reply_step("Built and paused.", []),
    ])
    await send(
        mclient, manager_app, chat,
        f"run an ad for our winter coats, 20 USD a day for 7 days in Lahore, link {SITE}", file,
    )

    model.assert_complete()
    creative = meta.created[2][1]["creative"]
    assert meta.created[2][0] == meta_ads.CREATE_AD_TOOL
    assert creative["message"] == AD_TEXT
    assert creative["image_url"].startswith("https://files.composio.example/")
    (run,) = (await mclient.get(f"/api/workflow-runs?chat_id={chat}", headers=ALICE)).json()
    assert run["steps"][0]["payload"]["details"]["ad"]["image"]["url"] == link(file)


async def test_a_missing_ad_picture_or_a_video_asks_for_a_picture(
    mclient: httpx.AsyncClient, manager_app: FastAPI, model: ScriptedModel
) -> None:
    chat = await new_chat(mclient)
    model.extend([hand("ad_designer"), [save_ad(image_url="")], reply_step("Add a picture.", [])])
    await send(mclient, manager_app, chat, f"make an ad for our coats, link {SITE}")
    assert (await detail(mclient, chat))["needs_file"] == "image"

    file = (await add(mclient, MP4, "clip.mp4")).json()
    model.extend([
        hand("ad_designer", call_id="h2"), [save_ad(image_url=link(file))],
        reply_step("Video ads aren't available yet.", [], "r2"),
    ])
    await send(mclient, manager_app, chat, "use this video", file)
    assert "video ads aren't available yet" in str(model.calls[-1].input)
    saved = await manager_state(manager_app, chat)
    assert saved is not None and saved["needs_file"] == "image" and "ad" not in saved
