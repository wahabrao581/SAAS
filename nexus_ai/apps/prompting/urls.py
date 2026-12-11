
import asyncio
import hmac
import os
import time
import zipfile
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import ValidationError
from starlette.background import BackgroundTask
from tortoise.functions import Sum

from apps.auth.models import User
from apps.auth.permissions import get_current_active_user
from apps.prompting.models import Asset
from apps.prompting.models import VideoClip, VideoProject, ClipStatus
from apps.prompting.storage import (
    MEDIA_ROOT,
    MEDIA_RETENTION_SECONDS,
    media_path,
    media_signature,
    media_url,
)
from apps.prompting.views import PromptingActionMixin

# Prompting actions support both HTTP requests and the optional realtime
# transport, so clients can continue polling when WebSockets are unavailable.

router = APIRouter(
    prefix="/prompting",
    tags=["Prompting"],
)

# No HTTP endpoints are registered here.
# Do not mount a second WebSocket endpoint here.
urlpatterns = []


class HttpPromptingActions(PromptingActionMixin):
    def __init__(self, user: User):
        self.user = user


def _has_supported_image_signature(mime_type: str, header: bytes) -> bool:
    if mime_type == "image/png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if mime_type == "image/jpeg":
        return header.startswith(b"\xff\xd8\xff")
    if mime_type == "image/webp":
        return header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    if mime_type == "image/gif":
        return header.startswith((b"GIF87a", b"GIF89a"))
    return False


@router.post("/actions/{action_name}")
async def dispatch_action(
    action_name: str,
    payload: dict,
    user: User = Depends(get_current_active_user),
):
    if action_name not in PromptingActionMixin.action_permissions:
        raise HTTPException(status_code=404, detail="Action not found.")
    handler = getattr(HttpPromptingActions(user), f"action_{action_name}", None)
    if handler is None:
        raise HTTPException(status_code=404, detail="Action not found.")
    try:
        return await handler(payload, {})
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/assets/upload")
async def upload_asset(
    file: UploadFile = File(...),
    project_id: UUID | None = Form(default=None),
    user: User = Depends(get_current_active_user),
):
    supported_types = {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/webp": ".webp",
        "image/gif": ".gif",
    }
    suffix = supported_types.get(file.content_type or "")
    if suffix is None:
        raise HTTPException(status_code=415, detail="Upload a PNG, JPEG, WebP, or GIF image.")
    if project_id is not None:
        from .services import _owned_project

        try:
            await _owned_project(user.id, project_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="Project not found.") from exc

    max_file_size = int(os.getenv("MAX_ASSET_BYTES", str(25 * 1024 * 1024)))
    quota_bytes = int(os.getenv("MEDIA_QUOTA_BYTES", str(1024**3)))
    usage = await Asset.filter(
        user_id=user.id,
        is_deleted=False,
    ).annotate(total=Sum("file_size")).values_list("total", flat=True).first()
    used_bytes = int(usage or 0)

    storage_key = f"users/{user.id}/assets/{uuid4()}{suffix}"
    destination = media_path(storage_key)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".upload")
    total = 0
    header = b""
    try:
        with temporary.open("wb") as output:
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                if total > max_file_size:
                    raise HTTPException(status_code=413, detail="Image exceeds the 25 MiB upload limit.")
                if not header:
                    header = chunk[:12]
                output.write(chunk)
        if total == 0:
            raise HTTPException(status_code=400, detail="The uploaded image is empty.")
        if not _has_supported_image_signature(file.content_type or "", header):
            raise HTTPException(status_code=415, detail="The uploaded file is not a supported image.")
        if used_bytes + total > quota_bytes:
            raise HTTPException(
                status_code=413,
                detail="Storage limit reached. Your account has a 1 GiB media quota.",
            )
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary.replace(destination)
        asset = await Asset.create(
            user_id=user.id,
            project_id=project_id,
            name=Path(file.filename or "reference-image").name[:255],
            asset_type="image",
            mime_type=file.content_type or "application/octet-stream",
            file_size=total,
            storage_provider="local",
            storage_key=storage_key,
            metadata={"retention_hours": int(os.getenv("MEDIA_RETENTION_HOURS", "48"))},
        )
    except Exception:
        temporary.unlink(missing_ok=True)
        destination.unlink(missing_ok=True)
        raise
    finally:
        await file.close()

    return {
        "id": str(asset.id),
        "name": asset.name,
        "mime_type": asset.mime_type,
        "file_size": asset.file_size,
        "url": media_url(asset.id, user.id),
    }


@router.get("/media/{asset_id}")
async def get_media(
    asset_id: UUID,
    expires: int,
    signature: str,
):
    if (
        expires < int(time.time())
        or expires > int(time.time()) + MEDIA_RETENTION_SECONDS + 60
    ):
        raise HTTPException(status_code=403, detail="Media link has expired.")
    asset = await Asset.get_or_none(id=asset_id, is_deleted=False)
    if asset is None:
        raise HTTPException(status_code=404, detail="Media not found.")
    expected = media_signature(asset.id, asset.user_id, expires)
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(status_code=403, detail="Invalid media link.")
    try:
        path = media_path(asset.storage_key)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Media not found.") from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Media file not found.")
    return FileResponse(path, media_type=asset.mime_type)


@router.delete("/projects/{project_id}")
async def delete_project(
    project_id: UUID,
    user: User = Depends(get_current_active_user),
):
    from .services import delete_project as delete_owned_project

    try:
        await delete_owned_project(user.id, project_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Project not found.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"project_id": str(project_id), "deleted": True}


@router.get("/projects/{project_id}/video")
async def download_project_video(
    project_id: UUID,
    user: User = Depends(get_current_active_user),
):
    project = await VideoProject.get_or_none(id=project_id, user_id=user.id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    if not project.final_video_storage_key:
        raise HTTPException(status_code=404, detail="The final video is not ready.")
    try:
        path = media_path(project.final_video_storage_key)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Video not found.") from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Video file not found.")
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=f"{project.name[:80] or 'project'}.mp4",
    )


@router.get("/storage/usage")
async def storage_usage(user: User = Depends(get_current_active_user)):
    usage = await Asset.filter(
        user_id=user.id,
        is_deleted=False,
    ).annotate(total=Sum("file_size")).values_list("total", flat=True).first()
    quota = int(os.getenv("MEDIA_QUOTA_BYTES", str(1024**3)))
    return {"used_bytes": int(usage or 0), "quota_bytes": quota}


@router.get("/projects/{project_id}/download")
async def download_project_clips(
    project_id: UUID,
    user: User = Depends(get_current_active_user),
):
    project = await VideoProject.get_or_none(id=project_id, user_id=user.id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    clips = await VideoClip.filter(
        project_id=project.id,
        status=ClipStatus.COMPLETED.value,
    ).order_by("sequence")
    available = [
        clip for clip in clips
        if clip.output_storage_key and media_path(clip.output_storage_key).is_file()
    ]
    if not available:
        raise HTTPException(status_code=404, detail="No generated clips are available to download.")

    download_dir = MEDIA_ROOT / "downloads"
    download_dir.mkdir(parents=True, exist_ok=True)
    archive_path = download_dir / f"{uuid4()}.zip"
    def create_archive() -> None:
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_STORED) as archive:
            for clip in available:
                archive.write(
                    media_path(clip.output_storage_key),
                    f"clips/scene-{clip.sequence:03d}.mp4",
                )
            if project.final_video_storage_key:
                final_path = media_path(project.final_video_storage_key)
                if final_path.is_file():
                    archive.write(final_path, "final-video.mp4")
    try:
        await asyncio.to_thread(create_archive)
    except OSError:
        archive_path.unlink(missing_ok=True)
        raise

    return FileResponse(
        archive_path,
        media_type="application/zip",
        filename=f"{project.name[:80] or 'project'}-clips.zip",
        background=BackgroundTask(lambda: archive_path.unlink(missing_ok=True)),
    )
