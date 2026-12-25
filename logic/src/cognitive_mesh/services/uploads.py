"""Pictures and videos the user adds in chat, used in posts and ads.

    save         check the real file type, clean pictures, store the file privately on this server
    attach       tie the files to the command they were sent with
    find         turn a file's reference into its row, only inside the caller's workspace
    public_link  a temporary public link, made right before Meta needs to download the file

Agents and approvals only see a reference (`media.UPLOAD_PREFIX` + id) and the file's SHA-256. The
reference never opens anywhere, so the file stays private until an approved post or a built ad
needs it, and an approval can wait for days without its link expiring.
"""

import asyncio
import hashlib
import io
import uuid
from collections.abc import AsyncIterator, Iterable
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from cognitive_mesh.db import Database
from cognitive_mesh.db.base import uuid7
from cognitive_mesh.integrations.gateway import (
    ActionRejectedError,
    IntegrationGateway,
    IntegrationUnavailableError,
)
from cognitive_mesh.integrations.media import UPLOAD_PREFIX, is_upload
from cognitive_mesh.models import Upload
from cognitive_mesh.services.accounts import Account
from cognitive_mesh.services.errors import ConflictError, DomainError, NotFoundError

MAX_IMAGE_BYTES = 25 * 1024 * 1024
MAX_VIDEO_BYTES = 100 * 1024 * 1024  # Instagram's limit for feed videos
MAX_PER_COMMAND = 4
MAX_PIXELS = 60_000_000
MAX_SIDE = 2048
PICTURE_FORMATS = ("JPEG", "PNG", "WEBP")
_EXTENSIONS = {"image/jpeg": "jpg", "video/mp4": "mp4", "video/quicktime": "mov"}
# Phone photo formats that share the MP4 container, so they must not pass as videos.
_PHOTO_BRANDS = (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1", b"avif", b"avis")
WRONG_TYPE = "Use a JPEG, PNG or WebP picture, or an MP4 or MOV video"
GONE = "The file is no longer available. Add it again."


class UploadError(DomainError):
    """The file can't be used. The message is safe to show the user."""

    status_code = 422


def reference(upload: Upload) -> str:
    return f"{UPLOAD_PREFIX}{upload.id}"


def record(upload: Upload) -> dict[str, Any]:
    """The same shape as a checked image link, so approvals sign the exact file."""
    return {
        "url": reference(upload), "sha256": upload.sha256, "content_type": upload.content_type,
        "size": upload.size, "width": upload.width, "height": upload.height,
    }


def describe(upload: Upload) -> str:
    """What the agents read next to the user's message."""
    what = "picture" if upload.kind == "image" else "video"
    size = f", {upload.width} x {upload.height}" if upload.width else ""
    return f'[The user attached a {what}: "{upload.filename}"{size}. Its link: {reference(upload)}]'


# ---------- saving ----------
def _clean_name(filename: str) -> str:
    name = "".join(c for c in filename.replace("\\", "/").split("/")[-1] if c.isprintable())
    return name.translate(str.maketrans("", "", '"[]<>'))[-120:].strip() or "file"


def _as_jpeg(data: bytes) -> tuple[bytes, int, int]:
    """A clean JPEG that Facebook, Instagram and Meta ads all accept: upright, at most 2048 pixels
    a side, and without hidden data such as the place the photo was taken."""
    try:
        with Image.open(io.BytesIO(data), formats=PICTURE_FORMATS) as picture:
            if picture.width * picture.height > MAX_PIXELS:
                raise UploadError("The picture has too many pixels. Use a smaller one.")
            upright = ImageOps.exif_transpose(picture).convert("RGBA")
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise UploadError(f"I couldn't read that file. {WRONG_TYPE}.") from exc
    upright.thumbnail((MAX_SIDE, MAX_SIDE))
    flat = Image.new("RGB", upright.size, (255, 255, 255))
    flat.paste(upright, mask=upright.getchannel("A"))
    out = io.BytesIO()
    flat.save(out, format="JPEG", quality=92, optimize=True)
    return out.getvalue(), flat.width, flat.height


def _store(directory: Path, upload_id: uuid.UUID, data: bytes) -> dict[str, Any]:
    """Check and write one file. The type comes from the bytes, not from what the browser said."""
    if len(data) < 12:
        raise UploadError("The file is empty")
    width = height = None
    if data[4:8] == b"ftyp":
        if data[8:12] in _PHOTO_BRANDS:
            raise UploadError("HEIC and AVIF photos don't work here. Save it as JPEG first.")
        content_type = "video/quicktime" if data[8:12] == b"qt  " else "video/mp4"
    else:
        if len(data) > MAX_IMAGE_BYTES:
            raise UploadError(f"Pictures can be at most {MAX_IMAGE_BYTES // 1024**2} MB")
        data, width, height = _as_jpeg(data)
        content_type = "image/jpeg"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{upload_id}.{_EXTENSIONS[content_type]}"
    path.write_bytes(data)
    return {
        "kind": "image" if content_type == "image/jpeg" else "video",
        "content_type": content_type, "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(), "width": width, "height": height,
        "path": str(path),
    }


async def save(
    session: AsyncSession, account: Account, directory: Path, *, filename: str,
    chunks: AsyncIterator[bytes],
) -> Upload:
    body = bytearray()
    async for chunk in chunks:
        body.extend(chunk)
        if len(body) > MAX_VIDEO_BYTES:
            raise UploadError(f"Files can be at most {MAX_VIDEO_BYTES // 1024**2} MB")
    upload_id = uuid7()
    stored = await asyncio.to_thread(_store, directory, upload_id, bytes(body))
    upload = Upload(
        id=upload_id, workspace_id=account.workspace.id, created_by=account.user.id,
        filename=_clean_name(filename), **stored,
    )
    session.add(upload)
    await session.commit()
    return upload


# ---------- reading ----------
async def get(session: AsyncSession, workspace_id: uuid.UUID, upload_id: uuid.UUID) -> Upload:
    upload = await session.scalar(
        select(Upload).where(Upload.id == upload_id, Upload.workspace_id == workspace_id)
    )
    if upload is None:
        raise NotFoundError("File not found")
    return upload


async def for_tasks(
    session: AsyncSession, workspace_id: uuid.UUID, task_ids: Iterable[uuid.UUID | None]
) -> dict[uuid.UUID, list[Upload]]:
    wanted = {task_id for task_id in task_ids if task_id is not None}
    rows = await session.scalars(
        select(Upload)
        .where(Upload.workspace_id == workspace_id, Upload.task_id.in_(wanted))
        .order_by(Upload.id)
    )
    found: dict[uuid.UUID, list[Upload]] = {}
    for row in rows:
        assert row.task_id is not None
        found.setdefault(row.task_id, []).append(row)
    return found


async def find(db: Database, workspace_id: uuid.UUID, link: str) -> Upload | None:
    """The uploaded file behind a reference, or None for an ordinary web link."""
    if not is_upload(link):
        return None
    try:
        upload_id = uuid.UUID(link.removeprefix(UPLOAD_PREFIX))
        async with db.sessionmaker() as session:
            return await get(session, workspace_id, upload_id)
    except (ValueError, NotFoundError) as exc:
        raise UploadError(GONE) from exc


# ---------- attaching and removing ----------
async def attach(
    session: AsyncSession, account: Account, task_id: uuid.UUID, upload_ids: list[uuid.UUID]
) -> None:
    """Tie files to a command, in the caller's transaction. Each file belongs to one command."""
    wanted = set(upload_ids)
    if not wanted:
        return
    if len(wanted) > MAX_PER_COMMAND:
        raise UploadError(f"Add at most {MAX_PER_COMMAND} files to one message")
    moved = await session.execute(
        update(Upload)
        .where(
            Upload.id.in_(wanted), Upload.workspace_id == account.workspace.id,
            Upload.task_id.is_(None),
        )
        .values(task_id=task_id)
    )
    if moved.rowcount != len(wanted):
        raise ConflictError(GONE)


async def remove(session: AsyncSession, account: Account, upload_id: uuid.UUID) -> None:
    """Delete a file the user took back before sending."""
    upload = await get(session, account.workspace.id, upload_id)
    if upload.task_id is not None:
        raise ConflictError("This file was already sent with a message")
    path = Path(upload.path)
    await session.delete(upload)
    await session.commit()
    path.unlink(missing_ok=True)


# ---------- sending ----------
async def public_link(
    db: Database, gateway: IntegrationGateway, *, user_id: str, workspace_id: uuid.UUID,
    toolkit: str, media: dict[str, Any],
) -> str:
    """A temporary link to the exact file in `media`. Raises ActionRejectedError (nothing sent)
    when the file is missing, belongs to someone else, or is not the one that was signed."""
    try:
        upload = await find(db, workspace_id, media["url"])
        if upload is None:
            return str(media["url"])
        data = await asyncio.to_thread(Path(upload.path).read_bytes)
    except (UploadError, OSError) as exc:
        raise ActionRejectedError(GONE) from exc
    if hashlib.sha256(data).hexdigest() != media["sha256"]:
        raise ActionRejectedError("The file changed after it was added")
    name = f"{upload.id}.{_EXTENSIONS[upload.content_type]}"
    try:
        return await gateway.share_file(
            user_id=user_id, toolkit_slug=toolkit, content=data, filename=name,
            mimetype=upload.content_type,
        )
    except IntegrationUnavailableError as exc:
        raise ActionRejectedError("I couldn't prepare the file for sending") from exc


async def with_public_link(
    db: Database, gateway: IntegrationGateway, *, user_id: str, workspace_id: uuid.UUID,
    toolkit: str, payload: dict[str, Any], arguments: dict[str, Any],
) -> dict[str, Any]:
    """The approved arguments, with the file's reference replaced by a link Meta can open."""
    media = payload.get("image") or payload.get("video")
    if not isinstance(media, dict) or not is_upload(media.get("url")):
        return arguments
    link = await public_link(
        db, gateway, user_id=user_id, workspace_id=workspace_id, toolkit=toolkit, media=media
    )
    return {key: link if value == media["url"] else value for key, value in arguments.items()}
