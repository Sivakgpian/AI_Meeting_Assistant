"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from meetmind import __version__
from meetmind.api import ws
from meetmind.api.routers import api_keys as api_keys_router  # Phase 7
from meetmind.api.routers import (
    audit,
    auth,
    health,
    intelligence,
    invites,
    jobs,
    meetings,
    speakers,
    teams,
    uploads,
    users,
)
from meetmind.api.routers import calendar as calendar_router  # Phase 7
from meetmind.api.routers import capture as capture_router  # Phase 5
from meetmind.api.routers import enterprise_admin as enterprise_admin_router  # Phase 7
from meetmind.api.routers import exports as exports_router  # Phase 4
from meetmind.api.routers import glossary as glossary_router  # Phase 8 glossary
from meetmind.api.routers import oidc as oidc_router  # Phase 7
from meetmind.api.routers import search as search_router  # Phase 4
from meetmind.api.routers import shares as shares_router  # Phase 7
from meetmind.api.routers import speaker_profiles as speaker_profiles_router  # Phase 6
from meetmind.core.errors import MeetMindError
from meetmind.core.logging import configure_logging, get_logger
from meetmind.core.redis import close_redis
from meetmind.core.settings import get_settings
from meetmind.db.session import dispose_engine

log = get_logger(__name__)

API_PREFIX = "/api/v1"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    settings = get_settings()
    log.info("api.start", version=__version__, env=settings.env)
    try:
        yield
    finally:
        await close_redis()
        await dispose_engine()
        log.info("api.stop")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="MeetMind API",
        version=__version__,
        lifespan=lifespan,
        max_body_size=settings.max_upload_bytes + (1 << 20),
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(MeetMindError)
    async def _domain_error(_: Request, exc: MeetMindError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message, "details": exc.details}},
        )

    for router in (
        health.router,
        auth.router,
        users.router,
        teams.router,
        invites.router,
        audit.router,
        meetings.router,
        intelligence.router,
        speakers.router,
        uploads.router,
        jobs.router,
        ws.router,
    ):
        app.include_router(router, prefix=API_PREFIX)
    app.include_router(search_router.router, prefix=API_PREFIX)  # Phase 4
    app.include_router(exports_router.router, prefix=API_PREFIX)  # Phase 4
    app.include_router(capture_router.router, prefix=API_PREFIX)  # Phase 5
    app.include_router(glossary_router.router, prefix=API_PREFIX)  # Phase 8 glossary
    app.include_router(speaker_profiles_router.router, prefix=API_PREFIX)  # Phase 6
    for phase7 in (  # Phase 7: enterprise
        api_keys_router.router,
        shares_router.router,
        enterprise_admin_router.router,
        oidc_router.router,
        calendar_router.router,
    ):
        app.include_router(phase7, prefix=API_PREFIX)
    app.include_router(enterprise_admin_router.metrics_router)  # GET /metrics (Prometheus)

    _mount_frontend(app, settings.frontend_dist)
    return app


def _mount_frontend(app: FastAPI, dist: str | None) -> None:
    """Serve the built SPA (production). Unknown paths fall back to index.html."""
    if not dist:
        return
    dist_path = Path(dist)
    index = dist_path / "index.html"
    if not index.is_file():
        log.warning("frontend.dist_missing", path=str(dist_path))
        return
    app.mount("/assets", StaticFiles(directory=dist_path / "assets"), name="assets")

    resolved_dist = dist_path.resolve()

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str) -> FileResponse:  # sync: runs in the threadpool, does disk I/O
        candidate = (dist_path / full_path).resolve()
        if full_path and candidate.is_file() and candidate.is_relative_to(resolved_dist):
            return FileResponse(candidate)
        return FileResponse(index)


app = create_app()
