import hashlib
import hmac
import os
import time
from pathlib import Path
from uuid import UUID

from apps.auth.config import auth_settings


PROJECT_ROOT = Path(__file__).resolve().parents[2]
configured_media_root = Path(os.getenv("MEDIA_ROOT", "./media"))
MEDIA_ROOT = (
    configured_media_root
    if configured_media_root.is_absolute()
    else PROJECT_ROOT / configured_media_root
).resolve()
MEDIA_RETENTION_SECONDS = int(os.getenv("MEDIA_RETENTION_HOURS", "48")) * 3600


def media_path(storage_key: str) -> Path:
    path = (MEDIA_ROOT / storage_key).resolve()
    if path != MEDIA_ROOT and MEDIA_ROOT not in path.parents:
        raise ValueError("Invalid media storage path.")
    return path


def media_signature(asset_id: UUID, user_id: UUID, expires_at: int) -> str:
    message = f"{asset_id}:{user_id}:{expires_at}".encode()
    return hmac.new(
        auth_settings.SECRET_KEY.encode(),
        message,
        hashlib.sha256,
    ).hexdigest()


def media_url(asset_id: UUID, user_id: UUID) -> str:
    expires_at = int(time.time()) + MEDIA_RETENTION_SECONDS
    signature = media_signature(asset_id, user_id, expires_at)
    return f"/prompting/media/{asset_id}?expires={expires_at}&signature={signature}"
