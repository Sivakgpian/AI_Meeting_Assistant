"""Org-admin endpoints for Phase 7: usage, retention policy, and the Prometheus endpoint."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Query, Request
from fastapi.responses import PlainTextResponse

from meetmind.api.request_info import client_ip
from meetmind.api.schemas.enterprise import (
    RetentionOut,
    RetentionRunOut,
    RetentionSettings,
    UsageOut,
)
from meetmind.audit.service import record_audit
from meetmind.auth.deps import OrgAdmin, SessionDep
from meetmind.core.crypto import constant_time_equal
from meetmind.core.errors import AuthenticationError, ValidationError
from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings
from meetmind.db.base import utcnow
from meetmind.db.models import Organization
from meetmind.db.session import get_session_factory
from meetmind.retention import service as retention
from meetmind.usage.service import compute_usage, render_metrics

log = get_logger(__name__)

router = APIRouter(prefix="/admin", tags=["admin"])
metrics_router = APIRouter(tags=["metrics"])

RETENTION_LAST_RUN_KEY = "mm:retention:last_run"


@router.get("/usage", response_model=UsageOut)
async def usage(
    session: SessionDep,
    user: OrgAdmin,
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = None,
) -> UsageOut:
    end = _aware(to) if to else utcnow()
    start = _aware(from_) if from_ else (end - timedelta(days=180)).replace(day=1)
    if start >= end:
        raise ValidationError("'from' must be before 'to'")
    if end - start > timedelta(days=3 * 366):
        raise ValidationError("Choose a range of at most three years")
    return await compute_usage(session, user.org_id, start, end)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def _last_run(org_id: str | None = None) -> datetime | None:
    """Latest of the instance-wide daily run and this organization's own "Run now"."""
    from meetmind.core.redis import get_redis

    keys = [RETENTION_LAST_RUN_KEY]
    if org_id:
        keys.append(f"{RETENTION_LAST_RUN_KEY}:{org_id}")
    try:
        raws = await get_redis().mget(keys)
    except Exception:  # noqa: BLE001 (informational only)
        return None
    runs = [datetime.fromisoformat(str(raw)) for raw in raws if raw]
    return max(runs) if runs else None


async def remember_retention_run(when: datetime, org_id: str | None = None) -> None:
    """Record a run: instance-wide (worker/CLI) when org_id is None, else for one org."""
    from meetmind.core.redis import get_redis

    key = f"{RETENTION_LAST_RUN_KEY}:{org_id}" if org_id else RETENTION_LAST_RUN_KEY
    try:
        await get_redis().set(key, when.isoformat())
    except Exception as exc:  # noqa: BLE001
        log.warning("retention.last_run_not_saved", error=str(exc))


@router.get("/retention", response_model=RetentionOut)
async def get_retention(session: SessionDep, user: OrgAdmin) -> RetentionOut:
    org = await session.get(Organization, user.org_id)
    assert org is not None
    return RetentionOut(
        retention_days=retention.org_retention_days(org),
        meetings_affected_now=await retention.count_expired(session, org, utcnow()),
        last_run_at=await _last_run(org.id),
    )


@router.put("/retention", response_model=RetentionOut)
async def set_retention(
    body: RetentionSettings, session: SessionDep, user: OrgAdmin, request: Request
) -> RetentionOut:
    org = await session.get(Organization, user.org_id)
    assert org is not None
    before = retention.org_retention_days(org)
    # Reassign (not mutate) so SQLAlchemy sees the JSONB change.
    org.settings = {**(org.settings or {}), "retention_days": body.retention_days}
    record_audit(
        session,
        action="org.retention_changed",
        org_id=org.id,
        actor_user_id=user.id,
        target_type="organization",
        target_id=org.id,
        ip=client_ip(request),
        meta={"before": before, "after": body.retention_days},
    )
    await session.flush()
    return RetentionOut(
        retention_days=body.retention_days,
        meetings_affected_now=await retention.count_expired(session, org, utcnow()),
        last_run_at=await _last_run(org.id),
    )


@router.post("/retention/run", response_model=RetentionRunOut)
async def run_retention_now(
    session: SessionDep, user: OrgAdmin, request: Request
) -> RetentionRunOut:
    record_audit(
        session,
        action="retention.run_requested",
        org_id=user.org_id,
        actor_user_id=user.id,
        ip=client_ip(request),
    )
    await session.commit()
    now = utcnow()
    # Only this admin's organization: an admin must not trigger deletions in (or learn counts
    # and meeting ids from) other organizations on the same instance.
    report = await retention.run_retention(get_session_factory(), now=now, org_id=user.org_id)
    await remember_retention_run(now, user.org_id)
    return RetentionRunOut(**report.__dict__)


@metrics_router.get("/metrics", include_in_schema=False)
async def metrics(session: SessionDep, request: Request) -> PlainTextResponse:
    token = get_settings().metrics_token
    if token:
        header = request.headers.get("authorization", "")
        supplied = header[7:] if header.lower().startswith("bearer ") else ""
        if not supplied or not constant_time_equal(supplied, token):
            raise AuthenticationError("Metrics token required")
    body = await render_metrics(session)
    return PlainTextResponse(body, media_type="text/plain; version=0.0.4; charset=utf-8")
