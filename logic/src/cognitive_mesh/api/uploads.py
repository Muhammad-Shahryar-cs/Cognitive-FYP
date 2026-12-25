"""Pictures and videos for posts and ads: add, see, and take back before sending."""

import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict

from cognitive_mesh.deps import CurrentAccountDep, SessionDep
from cognitive_mesh.services import uploads as upload_svc
from cognitive_mesh.services.errors import NotFoundError

router = APIRouter(prefix="/uploads", tags=["uploads"])


class UploadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    filename: str
    size: int
    width: int | None
    height: int | None


@router.post("", response_model=UploadOut, status_code=status.HTTP_201_CREATED)
async def add_upload(
    request: Request, account: CurrentAccountDep, session: SessionDep,
    filename: Annotated[str, Query(max_length=400)] = "file",
) -> UploadOut:
    """The request body is the file itself."""
    directory = Path(request.app.state.settings.uploads_dir)
    upload = await upload_svc.save(
        session, account, directory, filename=filename, chunks=request.stream()
    )
    return UploadOut.model_validate(upload)


@router.get("/{upload_id}/file")
async def read_upload(
    upload_id: uuid.UUID, account: CurrentAccountDep, session: SessionDep
) -> FileResponse:
    upload = await upload_svc.get(session, account.workspace.id, upload_id)
    if not Path(upload.path).is_file():
        raise NotFoundError("File not found")
    return FileResponse(
        upload.path, media_type=upload.content_type,
        headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"},
    )


@router.delete("/{upload_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_upload(
    upload_id: uuid.UUID, account: CurrentAccountDep, session: SessionDep
) -> None:
    await upload_svc.remove(session, account, upload_id)
