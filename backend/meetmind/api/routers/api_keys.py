"""Personal API keys (Phase 7). Managed only from a signed-in session, never with a key."""

from __future__ import annotations

from fastapi import APIRouter, Request
from sqlalchemy import select

from meetmind.api.request_info import client_ip
from meetmind.api.schemas.common import Message
from meetmind.api.schemas.enterprise import ApiKeyCreate, ApiKeyCreated, ApiKeyOut
from meetmind.audit.service import record_audit
from meetmind.auth.api_keys import create_api_key, key_is_active
from meetmind.auth.deps import InteractiveUser, SessionDep
from meetmind.core.errors import ConflictError, NotFoundError
from meetmind.db.base import utcnow
from meetmind.db.models import ApiKey, ApiKeyScope

router = APIRouter(prefix="/api-keys", tags=["api-keys"])

MAX_ACTIVE_KEYS_PER_USER = 20


def api_key_out(row: ApiKey) -> ApiKeyOut:
    return ApiKeyOut.model_validate(row).model_copy(update={"active": key_is_active(row, utcnow())})


@router.get("", response_model=list[ApiKeyOut])
async def list_keys(session: SessionDep, user: InteractiveUser) -> list[ApiKeyOut]:
    rows = await session.scalars(
        select(ApiKey).where(ApiKey.user_id == user.id).order_by(ApiKey.created_at.desc())
    )
    return [api_key_out(r) for r in rows.all()]


@router.post("", response_model=ApiKeyCreated, status_code=201)
async def create_key(
    body: ApiKeyCreate, session: SessionDep, user: InteractiveUser, request: Request
) -> ApiKeyCreated:
    now = utcnow()
    existing = (await session.scalars(select(ApiKey).where(ApiKey.user_id == user.id))).all()
    if sum(1 for k in existing if key_is_active(k, now)) >= MAX_ACTIVE_KEYS_PER_USER:
        raise ConflictError(f"At most {MAX_ACTIVE_KEYS_PER_USER} active keys; revoke one first")
    created = await create_api_key(
        session,
        user=user,
        name=body.name,
        scope=ApiKeyScope(body.scope),
        expires_in_days=body.expires_in_days,
    )
    record_audit(
        session,
        action="api_key.created",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="api_key",
        target_id=created.row.id,
        ip=client_ip(request),
        meta={"name": created.row.name, "scope": created.row.scope, "prefix": created.row.prefix},
    )
    return ApiKeyCreated(**api_key_out(created.row).model_dump(), key=created.key)


@router.delete("/{key_id}", response_model=Message)
async def revoke_key(
    key_id: str, session: SessionDep, user: InteractiveUser, request: Request
) -> Message:
    row = await session.get(ApiKey, key_id)
    # Org admins may revoke any key of their org (offboarding); others only their own.
    if (
        row is None
        or row.org_id != user.org_id
        or (row.user_id != user.id and not user.is_org_admin)
    ):
        raise NotFoundError("API key not found")
    if row.revoked_at is None:
        row.revoked_at = utcnow()
        record_audit(
            session,
            action="api_key.revoked",
            org_id=user.org_id,
            actor_user_id=user.id,
            target_type="api_key",
            target_id=row.id,
            ip=client_ip(request),
            meta={"name": row.name, "prefix": row.prefix, "owner_user_id": row.user_id},
        )
    return Message(message="API key revoked")
