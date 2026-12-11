from contextlib import asynccontextmanager
from fastapi import FastAPI

import env_config  # noqa: F401
from router import router
from db_config import TORTOISE_ORM, connect_db, disconnect_db
from rate_limit import RateLimitMiddleware, close_rate_limiter
from start import start_services, stop_services

@asynccontextmanager
async def lifespan(app: FastAPI):
    await connect_db()
    try:
        start_services()
        yield
    finally:
        stop_services()
        await close_rate_limiter()
        await disconnect_db()

app = FastAPI(lifespan=lifespan)
app.include_router(router)
app.add_middleware(RateLimitMiddleware)
