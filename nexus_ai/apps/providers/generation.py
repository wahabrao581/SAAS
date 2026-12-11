import asyncio
import base64
import json
import logging
import mimetypes
import os
import time
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit
from uuid import UUID

import httpx

from apps.prompting.models import (
    Asset,
    ClipAsset,
    ClipStatus,
    GenerationJob,
    JobStatus,
    VideoClip,
    VideoProject,
)
from apps.prompting.storage import media_path, media_url
from apps.subscriptions.models import CreditReservation, CreditReservationStatus
from apps.subscriptions.services import consume_reservation
from tortoise.functions import Sum

from .gpu import VastAIClient, VastAIError
from .models import Provider, ProviderModel


logger = logging.getLogger(__name__)


class GenerationProviderError(RuntimeError):
    pass


class GenerationCanceled(GenerationProviderError):
    pass


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _endpoint_url(base_url: str, endpoint: str) -> str:
    parsed_base = urlsplit(base_url)
    if parsed_base.scheme not in {"http", "https"} or not parsed_base.netloc:
        raise GenerationProviderError("Model base_url must be an absolute HTTP(S) URL.")
    if endpoint.startswith("http://") or endpoint.startswith("https://"):
        raise GenerationProviderError("Model endpoints must be relative to base_url.")
    return urljoin(base_url.rstrip("/") + "/", endpoint.lstrip("/"))


async def _clip_asset_inputs(clip: VideoClip, user_id: UUID) -> list[dict[str, Any]]:
    links = await ClipAsset.filter(clip_id=clip.id).select_related("asset").order_by("sequence")
    public_base = os.getenv("MEDIA_PUBLIC_BASE_URL", "").rstrip("/")
    assets = []
    for link in links:
        path = media_url(link.asset.id, user_id)
        if not public_base:
            raise GenerationProviderError(
                "Set MEDIA_PUBLIC_BASE_URL to a public API URL before generating with reference images."
            )
        assets.append({
            "url": f"{public_base}{path}",
            "role": link.role,
            "label": link.asset.name,
        })
    return assets


def _build_input_values(
    clip: VideoClip,
    configuration: dict[str, Any],
    assets: list[dict[str, Any]],
) -> list[Any]:
    settings = {
        **(configuration.get("defaults") or {}),
        **(clip.settings or {}),
    }
    settings.update(settings.pop("extra", {}) or {})
    first_frame = next(
        (asset["url"] for asset in assets if asset["role"] == "first_frame"),
        None,
    )
    last_frame = next(
        (asset["url"] for asset in assets if asset["role"] == "last_frame"),
        None,
    )
    values = {
        "prompt": clip.prompt,
        "settings": settings,
        "assets": assets,
        "references": assets,
        "resolution": settings.get("resolution"),
        "duration": settings.get("duration_seconds"),
        "duration_seconds": settings.get("duration_seconds"),
        "quality": settings.get("quality"),
        "aspect_ratio": settings.get("aspect_ratio"),
        "steps": settings.get("steps", settings.get("custom_steps")),
        "start_frame": first_frame,
        "first_frame": first_frame,
        "end_frame": last_frame,
        "last_frame": last_frame,
    }
    for key, value in settings.items():
        values.setdefault(key, value)
    input_fields = configuration.get("input_fields") or ["prompt", "settings", "assets"]
    if not isinstance(input_fields, list) or not all(isinstance(item, str) for item in input_fields):
        raise GenerationProviderError("Model input_fields must be a list of strings.")
    return [values.get(field) for field in input_fields]


def _auth_headers(configuration: dict[str, Any], provider_api_key_env: str | None) -> dict[str, str]:
    auth_type = str(configuration.get("auth_type", "none")).lower()
    if auth_type == "none":
        return {}
    variable = configuration.get("api_token_env") or provider_api_key_env
    token = os.getenv(str(variable)) if variable else None
    if not token:
        raise GenerationProviderError(
            "This model requires an API token; configure api_token_env in its JSON and set that environment variable."
        )
    if auth_type in {"bearer", "token"}:
        return {"Authorization": f"Bearer {token}"}
    if auth_type == "header":
        header_name = str(configuration.get("auth_header", "X-API-Key"))
        return {header_name: token}
    raise GenerationProviderError(f"Unsupported model auth_type: {auth_type}.")


def _path(endpoint: str) -> str:
    endpoint = endpoint.strip()
    if endpoint.startswith("http://") or endpoint.startswith("https://"):
        raise GenerationProviderError("Configured API endpoints must be relative paths.")
    return endpoint.lstrip("/")


async def _read_gradio_result(
    client: httpx.AsyncClient,
    base_url: str,
    configuration: dict[str, Any],
    endpoint: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    progress_callback,
) -> Any:
    submit_path = configuration.get("submit_endpoint")
    if submit_path:
        post_path = _path(str(submit_path))
    else:
        post_path = f"gradio_api/call/{_path(endpoint)}"
    response = await client.post(
        _endpoint_url(base_url, post_path),
        json=payload,
        headers=headers,
    )
    if response.status_code == 404 and not submit_path:
        response = await client.post(
            _endpoint_url(base_url, f"call/{_path(endpoint)}"),
            json=payload,
            headers=headers,
        )
    response.raise_for_status()
    try:
        result = response.json()
    except ValueError as exc:
        raise GenerationProviderError("Gradio returned invalid JSON when accepting the job.") from exc
    if not isinstance(result, dict):
        return result
    event_id = result.get("event_id")
    if not event_id:
        if result.get("data") is not None:
            return result["data"]
        raise GenerationProviderError("Gradio did not return an event ID or output data.")

    poll_template = str(configuration.get("poll_endpoint") or "")
    if poll_template:
        poll_path = poll_template.format(
            event_id=event_id,
            id=event_id,
            endpoint=endpoint,
        )
        if "{event_id}" not in poll_template and "{id}" not in poll_template:
            poll_path = f"{poll_path.rstrip('/')}/{event_id}"
    else:
        poll_path = f"gradio_api/call/{_path(endpoint)}/{event_id}"

    reconnects = 0
    retry_limit = configuration.get(
        "max_stream_reconnects",
        configuration.get("max_retries", 5),
    )
    max_reconnects = max(
        0,
        min(int(retry_limit), 20),
    )
    while True:
        async with client.stream(
            "GET",
            _endpoint_url(base_url, poll_path),
            headers=headers,
        ) as stream:
            stream.raise_for_status()
            event_name = ""
            async for line in stream.aiter_lines():
                if line.startswith("event:"):
                    event_name = line[6:].strip().lower()
                elif line.startswith("data:"):
                    raw_data = line[5:].strip()
                    if not raw_data or raw_data == "[DONE]":
                        continue
                    try:
                        event_data = json.loads(raw_data)
                    except json.JSONDecodeError:
                        continue
                    if event_name in {"error", "failed"}:
                        raise GenerationProviderError(f"Gradio generation failed: {str(event_data)[:500]}")
                    if event_name in {"complete", "completed"}:
                        return event_data
                    if progress_callback:
                        try:
                            await progress_callback(event_data)
                        except GenerationCanceled:
                            stop_endpoint = str(configuration.get("stop_endpoint") or "")
                            if stop_endpoint:
                                try:
                                    stop_path = _path(stop_endpoint)
                                    stop_path = (
                                        stop_path.replace("{event_id}", event_id)
                                        .replace("{id}", event_id)
                                        .replace("{endpoint}", endpoint)
                                    )
                                    stop_response = await client.post(
                                        _endpoint_url(base_url, stop_path),
                                        json={"event_id": event_id, "id": event_id},
                                        headers=headers,
                                    )
                                    stop_response.raise_for_status()
                                except (GenerationProviderError, httpx.HTTPError):
                                    logger.exception(
                                        "Could not stop Gradio event %s after cancellation",
                                        event_id,
                                    )
                            raise
        reconnects += 1
        if reconnects > max_reconnects:
            raise GenerationProviderError(
                "Gradio's event stream ended before generation completed."
            )
        await asyncio.sleep(min(2 ** reconnects, 10))


def _find_result_url(value: Any) -> str | None:
    if isinstance(value, str):
        if value.startswith(("http://", "https://", "data:")) or value.startswith("/"):
            return value
        return None
    if isinstance(value, list):
        for item in value:
            result = _find_result_url(item)
            if result:
                return result
    if isinstance(value, dict):
        for key in ("video", "url", "path", "name"):
            result = _find_result_url(value.get(key))
            if result:
                return result
        for item in value.values():
            result = _find_result_url(item)
            if result:
                return result
    return None


async def _save_generated_media(
    result: Any,
    base_url: str,
    user_id: UUID,
    project_id: UUID,
    clip_id: UUID,
) -> Asset:
    source = _find_result_url(result)
    if not source:
        raise GenerationProviderError("Gradio completed without returning a video URL.")
    storage_key = f"users/{user_id}/generated/{clip_id}.mp4"
    destination = media_path(storage_key)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(".mp4.download")
    max_bytes = int(os.getenv("MAX_GENERATED_VIDEO_BYTES", str(1024**3)))
    content_type = "video/mp4"
    usage = await Asset.filter(
        user_id=user_id,
        is_deleted=False,
    ).annotate(total=Sum("file_size")).values_list("total", flat=True).first()
    quota = int(os.getenv("MEDIA_QUOTA_BYTES", str(1024**3)))
    max_bytes = min(max_bytes, max(0, quota - int(usage or 0)))
    total = 0
    try:
        if source.startswith("data:"):
            header, encoded = source.split(",", 1)
            if ";base64" not in header:
                raise GenerationProviderError("Gradio returned an unsupported data URL.")
            content_type = header[5:].split(";", 1)[0] or content_type
            decoded = base64.b64decode(encoded, validate=True)
            if len(decoded) > max_bytes:
                raise GenerationProviderError("Generated video exceeds the server's file size limit.")
            temporary.write_bytes(decoded)
            total = len(decoded)
        else:
            video_url = source if source.startswith(("http://", "https://")) else urljoin(
                base_url.rstrip("/") + "/",
                source.lstrip("/"),
            )
            async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=20)) as client:
                async with client.stream("GET", video_url) as response:
                    response.raise_for_status()
                    content_type = response.headers.get("content-type", content_type).split(";")[0]
                    with temporary.open("wb") as output:
                        async for chunk in response.aiter_bytes(1024 * 1024):
                            total += len(chunk)
                            if total > max_bytes:
                                raise GenerationProviderError(
                                    "Generated video exceeds the server's file size limit."
                                )
                            output.write(chunk)
        if total == 0:
            raise GenerationProviderError("Gradio returned an empty video.")
        if not content_type.startswith("video/"):
            content_type = "video/mp4"
        temporary.replace(destination)
        filename = f"clip-{clip_id}{Path(mimetypes.guess_extension(content_type) or '.mp4').suffix}"
        asset = await Asset.create(
            user_id=user_id,
            project_id=project_id,
            name=filename,
            asset_type="video",
            mime_type=content_type,
            file_size=total,
            storage_provider="local",
            storage_key=storage_key,
            metadata={"clip_id": str(clip_id)},
        )
        return asset
    except Exception:
        temporary.unlink(missing_ok=True)
        destination.unlink(missing_ok=True)
        raise


async def _generate_clip(
    clip: VideoClip,
    job: GenerationJob,
    base_url: str,
    configuration: dict[str, Any],
    api_key_env: str | None,
) -> tuple[float, bool]:
    if job.status == JobStatus.CANCELED.value:
        clip.status = ClipStatus.CANCELED.value
        await clip.save(update_fields=["status", "updated_at"])
        return 0, False
    start = time.monotonic()
    clip.status = ClipStatus.PROCESSING.value
    clip.started_at = _utcnow()
    clip.progress = 5
    await clip.save(update_fields=["status", "started_at", "progress", "updated_at"])

    assets = await _clip_asset_inputs(clip, job.user_id)
    max_references = configuration.get("max_reference_images")
    if isinstance(max_references, int) and len(assets) > max_references:
        raise GenerationProviderError(
            f"Model {clip.model_name} accepts at most {max_references} reference images."
        )
    if assets and not configuration.get("supports_start_frame", False):
        if any(asset["role"] == "first_frame" for asset in assets):
            raise GenerationProviderError("The selected model does not support a start frame.")
    if assets and not configuration.get("supports_end_frame", False):
        if any(asset["role"] == "last_frame" for asset in assets):
            raise GenerationProviderError("The selected model does not support an end frame.")

    protocol = str(configuration.get("protocol", "gradio_queue"))
    if protocol != "gradio_queue":
        raise GenerationProviderError(f"Unsupported generation protocol: {protocol}.")
    auth_headers = _auth_headers(configuration, api_key_env)
    timeout = int(configuration.get("timeout_secs", 2700))
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(timeout, connect=20),
    ) as client:
        async def update_progress(event_data):
            current_job = await GenerationJob.get_or_none(id=job.id)
            if current_job is None or current_job.status == JobStatus.CANCELED.value:
                raise GenerationCanceled("Generation stopped by user.")
            if isinstance(event_data, dict):
                progress = event_data.get("progress")
                if isinstance(progress, (int, float)):
                    clip.progress = max(5, min(95, int(progress * 100 if progress <= 1 else progress)))
                    await clip.save(update_fields=["progress", "updated_at"])

        payload = {
            "data": _build_input_values(clip, configuration, assets),
        }
        generation_started = time.monotonic()
        try:
            result = await _read_gradio_result(
                client,
                base_url,
                configuration,
                str(configuration.get("api_endpoint", "start_generation")),
                payload,
                auth_headers,
                update_progress,
            )
        except (GenerationProviderError, httpx.HTTPError) as exc:
            elapsed = max(0, time.monotonic() - generation_started)
            billable = Decimal(str(elapsed)).quantize(
                Decimal("0.0001"),
                rounding=ROUND_HALF_UP,
            )
            clip.status = (
                ClipStatus.CANCELED.value
                if isinstance(exc, GenerationCanceled)
                else ClipStatus.FAILED.value
            )
            clip.error_message = None if isinstance(exc, GenerationCanceled) else str(exc)[:4000]
            clip.actual_credits = billable
            clip.gpu_seconds = billable
            clip.completed_at = _utcnow()
            await clip.save(
                update_fields=[
                    "status",
                    "error_message",
                    "actual_credits",
                    "gpu_seconds",
                    "completed_at",
                    "updated_at",
                ],
            )
            raise

    asset = await _save_generated_media(
        result,
        base_url,
        job.user_id,
        job.project_id,
        clip.id,
    )
    elapsed = max(0, time.monotonic() - start)
    clip.status = ClipStatus.COMPLETED.value
    clip.progress = 100
    clip.output_storage_key = asset.storage_key
    clip.output_url = media_url(asset.id, job.user_id)
    clip.output_duration = float(clip.settings.get("duration_seconds", 0)) or None
    clip.actual_credits = Decimal(str(elapsed)).quantize(
        Decimal("0.0001"),
        rounding=ROUND_HALF_UP,
    )
    clip.gpu_seconds = clip.actual_credits
    clip.completed_at = _utcnow()
    await clip.save(
        update_fields=[
            "status",
            "progress",
            "output_storage_key",
            "output_url",
            "output_duration",
            "actual_credits",
            "gpu_seconds",
            "completed_at",
            "updated_at",
        ],
    )
    return elapsed, True


async def _finalize_job(job_id: UUID) -> None:
    job = await GenerationJob.get_or_none(id=job_id)
    if job is None:
        return
    was_canceled = job.status == JobStatus.CANCELED.value
    clips = await VideoClip.filter(job_id=job_id)
    terminal = {
        ClipStatus.COMPLETED.value,
        ClipStatus.FAILED.value,
        ClipStatus.CANCELED.value,
    }
    if any(clip.status not in terminal for clip in clips):
        return

    successful = [clip for clip in clips if clip.status == ClipStatus.COMPLETED.value]
    failed = [clip for clip in clips if clip.status == ClipStatus.FAILED.value]
    job.completed_clips = len(successful)
    job.failed_clips = len(failed)
    job.gpu_seconds = sum((clip.gpu_seconds for clip in clips), Decimal("0"))
    job.actual_credits = sum((clip.actual_credits for clip in clips), Decimal("0"))
    update_fields = [
        "completed_clips",
        "failed_clips",
        "gpu_seconds",
        "actual_credits",
        "updated_at",
    ]
    if not was_canceled:
        job.status = (
            JobStatus.COMPLETED.value
            if not failed
            else JobStatus.PARTIAL.value
            if successful
            else JobStatus.FAILED.value
        )
        job.completed_at = _utcnow()
        update_fields.extend(["status", "completed_at"])
    await job.save(update_fields=update_fields)
    if job.credit_reservation_id:
        reservation = await CreditReservation.get_or_none(
            id=job.credit_reservation_id,
        )
        if reservation and reservation.status == CreditReservationStatus.RESERVED.value:
            await consume_reservation(
                reservation.id,
                actual_amount=job.actual_credits,
            )
    await VideoProject.filter(id=job.project_id).update(
        status="completed" if successful else "draft",
        total_generated_clips=len(successful),
    )


async def process_clip_batch(job_id: UUID, clip_ids: list[UUID]) -> None:
    job = await GenerationJob.get_or_none(id=job_id)
    if job is None:
        raise GenerationProviderError("Generation job not found.")
    if job.status in {
        JobStatus.COMPLETED.value,
        JobStatus.PARTIAL.value,
        JobStatus.FAILED.value,
    }:
        return
    if job.status == JobStatus.CANCELED.value:
        await _finalize_job(job.id)
        return
    model = await ProviderModel.filter(
        name=job.model_name,
        is_active=True,
    ).select_related("provider").first()
    if model is None:
        raise GenerationProviderError(f"Model {job.model_name!r} is unavailable.")
    configuration = model.capabilities if isinstance(model.capabilities, dict) else {}
    mode = str(configuration.get("hosting_mode", "gradio")).lower()
    clips = await VideoClip.filter(
        id__in=clip_ids,
        job_id=job.id,
    ).order_by("sequence")
    durations: list[tuple[VideoClip, float]] = []
    instance_id: str | None = None
    lease_started: float | None = None
    base_url = str(model.provider.base_url or configuration.get("base_url") or "")

    async def run_clips():
        for clip in clips:
            if clip.status in {
                ClipStatus.COMPLETED.value,
                ClipStatus.FAILED.value,
                ClipStatus.CANCELED.value,
            }:
                continue
            current_job = await GenerationJob.get_or_none(id=job.id)
            if current_job is None or current_job.status == JobStatus.CANCELED.value:
                clip.status = ClipStatus.CANCELED.value
                clip.completed_at = _utcnow()
                await clip.save(update_fields=["status", "completed_at", "updated_at"])
                continue
            claimed = await VideoClip.filter(
                id=clip.id,
                status__in=[ClipStatus.PENDING.value, ClipStatus.QUEUED.value],
            ).update(
                status=ClipStatus.PROCESSING.value,
                started_at=_utcnow(),
            )
            if claimed != 1:
                continue
            clip.status = ClipStatus.PROCESSING.value
            clip.started_at = _utcnow()
            clip_started = time.monotonic()
            try:
                elapsed, succeeded = await _generate_clip(
                    clip,
                    current_job,
                    base_url,
                    configuration,
                    model.provider.api_key_env,
                )
                if succeeded:
                    durations.append((clip, elapsed))
            except Exception as exc:
                logger.exception("Clip generation failed for clip %s", clip.id)
                measured = Decimal(
                    str(max(0, time.monotonic() - clip_started))
                ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                clip.gpu_seconds = max(clip.gpu_seconds, measured)
                clip.actual_credits = max(clip.actual_credits, measured)
                current_job = await GenerationJob.get_or_none(id=job.id)
                canceled = current_job is None or current_job.status == JobStatus.CANCELED.value
                clip.status = ClipStatus.CANCELED.value if canceled else ClipStatus.FAILED.value
                clip.error_message = None if canceled else str(exc)[:4000]
                clip.completed_at = _utcnow()
                await clip.save(
                    update_fields=[
                        "status",
                        "error_message",
                        "gpu_seconds",
                        "actual_credits",
                        "completed_at",
                        "updated_at",
                    ],
                )

    try:
        if mode in {"vast", "vastai", "vast.ai"}:
            provider_settings = (
                model.provider.settings
                if isinstance(model.provider.settings, dict)
                else {}
            )
            managed_vast_provider = await Provider.get_or_none(name="vastai")
            if managed_vast_provider and isinstance(managed_vast_provider.settings, dict):
                provider_settings = {
                    **provider_settings,
                    **managed_vast_provider.settings,
                }
            api_key = None
            encrypted_key = provider_settings.get("vast_api_key_encrypted")
            if encrypted_key:
                from .secrets import decrypt_provider_secret

                api_key = decrypt_provider_secret(encrypted_key)
            async with VastAIClient(
                api_key=api_key,
                template_hash_id=(
                    provider_settings.get("template_hash_id")
                    or configuration.get("vast_template_hash_id")
                ),
                image=(
                    provider_settings.get("docker_image")
                    or configuration.get("vast_image")
                ),
                gpu_query=(
                    provider_settings.get("gpu_query")
                    or configuration.get("vast_gpu_query")
                ),
                disk_gb=provider_settings.get("disk_gb"),
                container_args=provider_settings.get("container_args"),
                startup_timeout_secs=provider_settings.get("startup_timeout_secs"),
                port=int(
                    provider_settings.get(
                        "gradio_port",
                        configuration.get("gradio_port", 7860),
                    )
                ),
            ) as vast:
                instance_id, base_url = await vast.create_worker(
                    f"framecraft-{job.id}-{clip_ids[0]}"
                )
                lease_started = time.monotonic()
                try:
                    await run_clips()
                finally:
                    await vast.destroy_worker(instance_id)
                    chargeable_clips = [
                        clip for clip in clips
                        if clip.status in {
                            ClipStatus.COMPLETED.value,
                            ClipStatus.FAILED.value,
                        }
                    ]
                    if chargeable_clips:
                        lease_seconds = max(0, time.monotonic() - lease_started)
                        measured = sum(float(clip.gpu_seconds) for clip in chargeable_clips)
                        overhead = Decimal(str(max(0, lease_seconds - measured))).quantize(
                            Decimal("0.0001"),
                            rounding=ROUND_HALF_UP,
                        )
                        clip = chargeable_clips[0]
                        clip.gpu_seconds = (
                            clip.gpu_seconds + overhead
                        ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                        clip.actual_credits = clip.gpu_seconds
                        await clip.save(update_fields=["gpu_seconds", "actual_credits", "updated_at"])
        elif mode in {"gradio", "direct", "direct_gradio"}:
            if not base_url:
                raise GenerationProviderError("Set base_url for direct Gradio mode.")
            await run_clips()
        else:
            raise GenerationProviderError(f"Unsupported hosting_mode: {mode}.")
    except (GenerationProviderError, httpx.HTTPError, OSError, ValueError):
        for clip in clips:
            if clip.status in {ClipStatus.PENDING.value, ClipStatus.QUEUED.value}:
                clip.status = ClipStatus.FAILED.value
                clip.error_message = "GPU worker could not be started."
                clip.completed_at = _utcnow()
                await clip.save(
                    update_fields=["status", "error_message", "completed_at", "updated_at"],
                )
        raise
    finally:
        await _finalize_job(job.id)
