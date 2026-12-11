import hashlib
import logging
import os

from fastapi import Request
from redis.asyncio import Redis
from redis.exceptions import RedisError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response


logger = logging.getLogger(__name__)
redis_client = Redis.from_url(
    os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/1"),
    socket_connect_timeout=2,
)


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            client_ip = request.client.host if request.client else "unknown"
            ip_key = hashlib.sha256(client_ip.encode()).hexdigest()
            path = request.url.path
            limit, window = self._policy(path)
            bucket = int(__import__("time").time()) // window
            key = f"framecraft:rate:{ip_key}:{path}:{bucket}"
            try:
                count = await redis_client.incr(key)
                if count == 1:
                    await redis_client.expire(key, window + 1)
            except RedisError:
                logger.exception("Rate limiter could not access Redis.")
                return JSONResponse(
                    {"detail": "Request protection is temporarily unavailable."},
                    status_code=503,
                )
            if count > limit:
                return JSONResponse(
                    {"detail": "Too many requests. Please try again later."},
                    status_code=429,
                    headers={"Retry-After": str(window)},
                )

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        return response

    @staticmethod
    def _policy(path: str) -> tuple[int, int]:
        if path == "/user/login":
            return 8, 300
        if path == "/user/signup":
            return 5, 3600
        if path == "/prompting/assets/upload":
            return 20, 60
        if path == "/providers/models/import-config":
            return 10, 60
        return 180, 60


async def close_rate_limiter() -> None:
    await redis_client.aclose()
