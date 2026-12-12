"""Audit logging. Rows are added to the caller's session and committed with the request."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.db.models import AuditLog


def record_audit(
    session: AsyncSession,
    *,
    action: str,
    org_id: str | None,
    actor_user_id: str | None,
    target_type: str | None = None,
    target_id: str | None = None,
    ip: str | None = None,
    meta: dict[str, Any] | None = None,
) -> AuditLog:
    row = AuditLog(
        org_id=org_id,
        actor_user_id=actor_user_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        ip=ip,
        meta=meta or {},
    )
    session.add(row)
    return row
