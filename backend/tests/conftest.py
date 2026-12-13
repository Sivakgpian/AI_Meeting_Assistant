"""Shared fixtures. Integration tests spin up Postgres (pgvector) and Redis with testcontainers
when Docker is available; otherwise they are skipped with a clear reason."""

from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    import httpx

# Shared test helpers (support_llm.py) live next to this file.
sys.path.insert(0, str(Path(__file__).resolve().parent))

os.environ.setdefault("MM_SECRET_KEY", "test-secret-key-0123456789abcdef")
os.environ.setdefault("MM_ENV", "test")
os.environ.setdefault("MM_ALLOW_REGISTRATION", "false")
os.environ.setdefault("MM_STORAGE_BACKEND", "local")
os.environ.setdefault("MM_LOCAL_STORAGE_ROOT", tempfile.mkdtemp(prefix="meetmind-storage-"))
os.environ.setdefault("MM_WORK_DIR", tempfile.mkdtemp(prefix="meetmind-work-"))
os.environ.setdefault("MM_DEVICE", "cpu")


def _docker_available() -> bool:
    try:
        import docker  # type: ignore[import-not-found]

        docker.from_env().ping()
        return True
    except Exception:  # noqa: BLE001
        return False


def _ci_services() -> bool:
    """CI provides Postgres/Redis as service containers via MM_DATABASE_URL / MM_REDIS_URL."""
    return os.environ.get("MM_CI_SERVICES") == "1"


@pytest.fixture(scope="session")
def docker_required() -> None:
    if _ci_services():
        return
    if not _docker_available():
        pytest.skip("Docker is not available; integration tests skipped")


@pytest.fixture(scope="session")
def pg_url(docker_required: None) -> Iterator[str]:
    if _ci_services():
        yield os.environ["MM_DATABASE_URL"]
        return
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer("pgvector/pgvector:pg17", driver="asyncpg") as pg:
        yield pg.get_connection_url()


@pytest.fixture(scope="session")
def redis_url(docker_required: None) -> Iterator[str]:
    if _ci_services():
        yield os.environ["MM_REDIS_URL"]
        return
    from testcontainers.redis import RedisContainer

    with RedisContainer("redis:7-alpine") as redis:
        host = redis.get_container_host_ip()
        port = redis.get_exposed_port(6379)
        yield f"redis://{host}:{port}/0"


@pytest.fixture(scope="session")
def configured_env(pg_url: str, redis_url: str) -> Iterator[None]:
    os.environ["MM_DATABASE_URL"] = pg_url
    os.environ["MM_REDIS_URL"] = redis_url
    from meetmind.core import settings as settings_module

    settings_module.get_settings.cache_clear()
    yield
    settings_module.get_settings.cache_clear()


@pytest.fixture(scope="session")
def migrated_db(configured_env: None) -> None:
    from alembic import command
    from meetmind.cli import _alembic_config

    command.upgrade(_alembic_config(), "head")


async def _reset_connections() -> None:
    """Engines and Redis clients are process-wide caches bound to an event loop; each test runs
    on a fresh loop, so drop them before and after every test."""
    from meetmind.core.redis import close_redis
    from meetmind.db.session import dispose_engine

    await close_redis()
    await dispose_engine()


@pytest.fixture
async def client(migrated_db: None) -> AsyncIterator[httpx.AsyncClient]:
    import httpx
    from asgi_lifespan import LifespanManager

    from meetmind.api.app import create_app

    await _reset_connections()
    app = create_app()
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", headers={"X-Requested-With": "MeetMind"}
        ) as ac:
            yield ac


@pytest.fixture
async def truncate_db(migrated_db: None) -> AsyncIterator[None]:
    """Clean every table between tests so each test starts from an empty organization."""
    from sqlalchemy import text

    from meetmind.db.session import get_session_factory

    yield
    await _reset_connections()
    # Rate-limit counters live in Redis; every test starts with a clean slate.
    from meetmind.core.redis import get_redis

    await get_redis().flushdb()
    async with get_session_factory()() as session:
        # Every application table (new phases add tables without touching this fixture).
        tables = (
            await session.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                    "AND tablename <> 'alembic_version'"
                )
            )
        ).scalars()
        names = ", ".join(f'"{t}"' for t in tables)
        if names:
            await session.execute(text(f"TRUNCATE {names} CASCADE"))
        await session.commit()
    await _reset_connections()
