"""Fapix database configuration."""

import os
from pathlib import Path

import env_config  # noqa: F401


PROJECT_DIR = Path(__file__).resolve().parent
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./db.sqlite3")
if not DATABASE_URL.startswith("sqlite:///"):
    raise ValueError("DATABASE_URL must use local SQLite (sqlite:///...).")

database_path = Path(DATABASE_URL.removeprefix("sqlite:///"))
if not database_path.is_absolute():
    database_path = PROJECT_DIR / database_path
database_path = database_path.resolve()
database_path.parent.mkdir(parents=True, exist_ok=True)
DATABASE_URL = f"sqlite:///{database_path.as_posix()}"

TORTOISE_ORM = {
    "connections": {
        "default": DATABASE_URL,
    },
    "apps": {
        "models": {
            "models": [
            "apps.auth.models",
            "apps.prompting.models",
            "apps.providers.models",
            "apps.subscriptions.models",
            "aerich.models",
            ],
            "default_connection": "default",
        },
    },
}


async def connect_db() -> None:
    from tortoise import Tortoise

    await Tortoise.init(config=TORTOISE_ORM, _enable_global_fallback=True)


async def disconnect_db() -> None:
    from tortoise import Tortoise

    await Tortoise.close_connections()
