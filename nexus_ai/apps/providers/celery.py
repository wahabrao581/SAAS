import asyncio
import logging
from uuid import UUID

from celery import shared_task

from .generation import process_clip_batch


logger = logging.getLogger(__name__)


def _run(coro):
    return asyncio.run(coro)


async def _fail_batch(job_id: UUID, clip_ids: list[UUID], message: str) -> None:
    from datetime import datetime, timezone

    from apps.prompting.models import ClipStatus, GenerationJob, JobStatus, VideoClip
    from apps.providers.generation import _finalize_job

    job = await GenerationJob.get_or_none(id=job_id)
    if job is None or job.status == JobStatus.CANCELED.value:
        return
    for clip in await VideoClip.filter(id__in=clip_ids, job_id=job_id):
        if clip.status in {ClipStatus.PENDING.value, ClipStatus.QUEUED.value, ClipStatus.PROCESSING.value}:
            clip.status = ClipStatus.FAILED.value
            clip.error_message = message[:4000]
            clip.completed_at = datetime.now(timezone.utc)
            await clip.save(
                update_fields=["status", "error_message", "completed_at", "updated_at"],
            )
    await _finalize_job(job_id)


@shared_task(
    name="providers.generate_clip_batch",
    bind=True,
    max_retries=2,
    default_retry_delay=20,
)
def generate_clip_batch_task(self, job_id: str, clip_ids: list[str]):
    try:
        return _run(
            process_clip_batch(
                UUID(job_id),
                [UUID(clip_id) for clip_id in clip_ids],
            )
        )
    except Exception as exc:
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc)
        try:
            _run(
                _fail_batch(
                    UUID(job_id),
                    [UUID(clip_id) for clip_id in clip_ids],
                    f"GPU worker failed after retries: {exc}",
                )
            )
        except Exception:
            logger.exception("Could not finalize failed generation batch %s", job_id)
        raise
