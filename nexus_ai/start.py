import fcntl
import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import env_config  # noqa: F401
import redis

from apps.prompting.storage import MEDIA_ROOT


PROJECT_ROOT = Path(__file__).resolve().parent
LOG_ROOT = PROJECT_ROOT / "logs"
logger = logging.getLogger("framecraft.services")
_processes: list[tuple[subprocess.Popen, object]] = []
_lock_handle = None


def _start_process(command: list[str], log_name: str) -> subprocess.Popen:
    LOG_ROOT.mkdir(parents=True, exist_ok=True)
    log_file = (LOG_ROOT / log_name).open("a", encoding="utf-8")
    try:
        process = subprocess.Popen(
            command,
            cwd=PROJECT_ROOT,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except Exception:
        log_file.close()
        raise
    _processes.append((process, log_file))
    logger.info("Started %s (pid %s); output: %s", command[0], process.pid, log_name)
    return process


def _acquire_service_lock() -> bool:
    global _lock_handle
    LOG_ROOT.mkdir(parents=True, exist_ok=True)
    _lock_handle = (LOG_ROOT / "services.lock").open("a", encoding="utf-8")
    try:
        fcntl.flock(_lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        _lock_handle.close()
        _lock_handle = None
        logger.info("Managed services are already owned by another app process.")
        return False
    return True


def _redis_ready(broker_url: str) -> bool:
    try:
        client = redis.Redis.from_url(broker_url, socket_connect_timeout=1)
        try:
            return bool(client.ping())
        finally:
            client.close()
    except redis.RedisError:
        return False


def _start_local_redis(broker_url: str) -> None:
    parsed = urlsplit(broker_url)
    if parsed.scheme not in {"redis", "rediss"} or parsed.hostname not in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        raise RuntimeError("The configured Celery Redis broker is not reachable.")
    executable = shutil.which("redis-server")
    if executable is None:
        raise RuntimeError("Redis is unavailable and redis-server is not installed.")
    port = parsed.port or 6379
    process = _start_process(
        [
            executable,
            "--bind",
            "127.0.0.1",
            "::1",
            "--protected-mode",
            "yes",
            "--port",
            str(port),
            "--save",
            "",
            "--appendonly",
            "no",
        ],
        "redis.log",
    )
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("redis-server exited during startup; see logs/redis.log.")
        if _redis_ready(broker_url):
            return
        time.sleep(0.25)
    raise RuntimeError("redis-server did not become ready; see logs/redis.log.")


def start_services() -> None:
    if os.getenv("FRAMECRAFT_SERVICES_STARTED") == "1":
        return
    if not _acquire_service_lock():
        return

    try:
        MEDIA_ROOT.mkdir(parents=True, exist_ok=True)
        broker_url = os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/1")
        if not _redis_ready(broker_url):
            _start_local_redis(broker_url)

        process = _start_process(
            [
                sys.executable,
                "-m",
                "celery",
                "-A",
                "celery_app:app",
                "worker",
                "--loglevel=INFO",
                "--concurrency=1",
                "--beat",
            ],
            "celery.log",
        )
        time.sleep(0.5)
        if process.poll() is not None:
            raise RuntimeError("Celery exited during startup; see logs/celery.log.")
    except Exception:
        stop_services()
        raise


def stop_services() -> None:
    global _lock_handle
    for process, log_file in reversed(_processes):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        log_file.close()
    _processes.clear()
    if _lock_handle is not None:
        fcntl.flock(_lock_handle.fileno(), fcntl.LOCK_UN)
        _lock_handle.close()
        _lock_handle = None


if __name__ == "__main__":
    import uvicorn

    start_services()
    os.environ["FRAMECRAFT_SERVICES_STARTED"] = "1"
    try:
        uvicorn.run("main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
    finally:
        stop_services()
