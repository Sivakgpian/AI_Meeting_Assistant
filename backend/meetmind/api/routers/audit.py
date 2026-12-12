from __future__ import annotations

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from meetmind.api.schemas.audit import AuditOut
from meetmind.api.schemas.common import Page
from meetmind.auth.deps import OrgAdmin, SessionDep
from meetmind.db.models import AuditLog

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("", response_model=Page[AuditOut])
async def list_audit(
    session: SessionDep,
    user: OrgAdmin,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    action: str | None = Query(default=None, max_length=100),
) -> Page[AuditOut]:
    base = select(AuditLog).where(AuditLog.org_id == user.org_id)
    if action:
        base = base.where(AuditLog.action.like(f"{action}%"))
    total = await session.scalar(select(func.count()).select_from(base.subquery()))
    rows = await session.scalars(
        base.order_by(AuditLog.created_at.desc()).limit(limit).offset(offset)
    )
    return Page(
        items=[AuditOut.model_validate(r) for r in rows.all()],
        total=int(total or 0),
        limit=limit,
        offset=offset,
    )
