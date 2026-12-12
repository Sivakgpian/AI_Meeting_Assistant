from __future__ import annotations

from fastapi import APIRouter, Request
from sqlalchemy import select

from meetmind.api.request_info import client_ip
from meetmind.api.schemas.auth import InviteCreate, InviteOut
from meetmind.api.schemas.common import Message
from meetmind.audit.service import record_audit
from meetmind.auth import service as auth_service
from meetmind.auth.deps import CurrentUser, OrgAdmin, SessionDep, get_team_role
from meetmind.core.errors import NotFoundError, PermissionDeniedError, ValidationError
from meetmind.db.base import utcnow
from meetmind.db.models import Invite, TeamRole

router = APIRouter(prefix="/invites", tags=["invites"])


@router.post("", response_model=InviteOut, status_code=201)
async def create_invite(
    body: InviteCreate, session: SessionDep, user: CurrentUser, request: Request
) -> InviteOut:
    # Org admins may invite anyone; team admins may invite members into their own team only.
    if not user.is_org_admin:
        if body.is_org_admin or not body.team_id:
            raise PermissionDeniedError("Only organization admins can invite without a team")
        if await get_team_role(session, user, body.team_id) != TeamRole.team_admin:
            raise PermissionDeniedError("Team admin required")
    if body.team_role and not body.team_id:
        raise ValidationError("team_role requires team_id")
    created = await auth_service.create_invite(
        session,
        org_id=user.org_id,
        email=body.email,
        invited_by=user,
        is_org_admin=body.is_org_admin,
        team_id=body.team_id,
        team_role=body.team_role or (TeamRole.member if body.team_id else None),
    )
    record_audit(
        session,
        action="invite.created",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="invite",
        target_id=created.invite.id,
        ip=client_ip(request),
        meta={"email": created.invite.email, "team_id": body.team_id},
    )
    out = InviteOut.model_validate(created.invite)
    return out.model_copy(update={"link": created.link})


@router.get("", response_model=list[InviteOut])
async def list_invites(session: SessionDep, user: OrgAdmin) -> list[InviteOut]:
    rows = await session.scalars(
        select(Invite)
        .where(Invite.org_id == user.org_id, Invite.accepted_at.is_(None))
        .order_by(Invite.created_at.desc())
    )
    now = utcnow()
    return [
        InviteOut.model_validate(i)
        for i in rows.all()
        if i.revoked_at is None and i.expires_at > now
    ]


@router.delete("/{invite_id}", response_model=Message)
async def revoke_invite(
    invite_id: str, session: SessionDep, user: OrgAdmin, request: Request
) -> Message:
    invite = await session.get(Invite, invite_id)
    if invite is None or invite.org_id != user.org_id:
        raise NotFoundError("Invite not found")
    invite.revoked_at = utcnow()
    record_audit(
        session,
        action="invite.revoked",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="invite",
        target_id=invite.id,
        ip=client_ip(request),
    )
    return Message(message="Invite revoked")
