from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import text

from meetmind import __version__
from meetmind.core.redis import get_redis
from meetmind.core.settings import get_settings
from meetmind.db.session import get_session_factory

router = APIRouter(tags=["health"])


class Health(BaseModel):
    status: str
    version: str
    env: str


class Readiness(Health):
    database: str
    redis: str


@router.get("/health", response_model=Health)
async def health() -> Health:
    return Health(status="ok", version=__version__, env=get_settings().env)


@router.get("/health/ready", response_model=Readiness)
async def readiness() -> Readiness:
    db_status = "ok"
    redis_status = "ok"
    try:
        async with get_session_factory()() as session:
            await session.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        db_status = f"error: {type(exc).__name__}"
    try:
        await get_redis().ping()
    except Exception as exc:  # noqa: BLE001
        redis_status = f"error: {type(exc).__name__}"
    overall = "ok" if db_status == "ok" and redis_status == "ok" else "degraded"
    return Readiness(
        status=overall,
        version=__version__,
        env=get_settings().env,
        database=db_status,
        redis=redis_status,
    )
