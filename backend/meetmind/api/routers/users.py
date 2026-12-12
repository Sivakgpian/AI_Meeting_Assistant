from __future__ import annotations

from fastapi import APIRouter, Request
from sqlalchemy import select

from meetmind.api.request_info import client_ip
from meetmind.api.schemas.auth import UserOut, UserUpdate
from meetmind.api.serializers import user_out, users_out
from meetmind.audit.service import record_audit
from meetmind.auth import service as auth_service
from meetmind.auth.deps import CurrentUser, SessionDep
from meetmind.core.errors import NotFoundError, PermissionDeniedError, ValidationError
from meetmind.db.models import User

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=list[UserOut])
async def list_users(session: SessionDep, user: CurrentUser) -> list[UserOut]:
    rows = await session.scalars(
        select(User).where(User.org_id == user.org_id).order_by(User.name, User.email)
    )
    return await users_out(session, list(rows.all()))


@router.get("/{user_id}", response_model=UserOut)
async def get_user(user_id: str, session: SessionDep, user: CurrentUser) -> UserOut:
    target = await session.get(User, user_id)
    if target is None or target.org_id != user.org_id:
        raise NotFoundError("User not found")
    return await user_out(session, target)


@router.patch("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: str, body: UserUpdate, session: SessionDep, user: CurrentUser, request: Request
) -> UserOut:
    target = await session.get(User, user_id)
    if target is None or target.org_id != user.org_id:
        raise NotFoundError("User not found")
    is_self = target.id == user.id
    if not user.is_org_admin and not is_self:
        raise PermissionDeniedError("You can only edit your own profile")
    changes: dict[str, object] = {}
    if body.name is not None:
        target.name = body.name.strip()
        changes["name"] = target.name
    if body.is_org_admin is not None or body.is_active is not None:
        if not user.is_org_admin:
            raise PermissionDeniedError("Organization admin required")
        if is_self and (body.is_org_admin is False or body.is_active is False):
            raise ValidationError("You cannot demote or deactivate yourself")
        if body.is_org_admin is not None:
            target.is_org_admin = body.is_org_admin
            changes["is_org_admin"] = body.is_org_admin
        if body.is_active is not None:
            target.is_active = body.is_active
            changes["is_active"] = body.is_active
            if not body.is_active:
                await auth_service.revoke_all_sessions(session, target.id)
    if changes:
        record_audit(
            session,
            action="user.updated",
            org_id=user.org_id,
            actor_user_id=user.id,
            target_type="user",
            target_id=target.id,
            ip=client_ip(request),
            meta=changes,
        )
    return await user_out(session, target)
