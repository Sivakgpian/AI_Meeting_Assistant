from __future__ import annotations

from fastapi import APIRouter, Request
from sqlalchemy import func, select

from meetmind.api.request_info import client_ip
from meetmind.api.schemas.common import Message
from meetmind.api.schemas.teams import (
    MemberAdd,
    MemberOut,
    MemberUpdate,
    TeamCreate,
    TeamOut,
    TeamUpdate,
)
from meetmind.audit.service import record_audit
from meetmind.auth.deps import CurrentUser, OrgAdmin, SessionDep, TeamAdmin, TeamMember
from meetmind.auth.service import slugify
from meetmind.core.errors import ConflictError, NotFoundError, ValidationError
from meetmind.db.models import Team, TeamMembership, TeamRole, User

router = APIRouter(prefix="/teams", tags=["teams"])


async def _team_out(session: SessionDep, team: Team, user: User) -> TeamOut:
    count = await session.scalar(
        select(func.count()).select_from(TeamMembership).where(TeamMembership.team_id == team.id)
    )
    membership = await session.scalar(
        select(TeamMembership).where(
            TeamMembership.team_id == team.id, TeamMembership.user_id == user.id
        )
    )
    return TeamOut.model_validate(team).model_copy(
        update={"member_count": int(count or 0), "my_role": membership.role if membership else None}
    )


async def _unique_slug(session: SessionDep, org_id: str, name: str) -> str:
    base = slugify(name)
    slug = base
    suffix = 2
    while await session.scalar(select(Team.id).where(Team.org_id == org_id, Team.slug == slug)):
        slug = f"{base}-{suffix}"
        suffix += 1
    return slug


@router.get("", response_model=list[TeamOut])
async def list_teams(session: SessionDep, user: CurrentUser) -> list[TeamOut]:
    teams = await session.scalars(
        select(Team).where(Team.org_id == user.org_id).order_by(Team.name)
    )
    return [await _team_out(session, team, user) for team in teams.all()]


@router.post("", response_model=TeamOut, status_code=201)
async def create_team(
    body: TeamCreate, session: SessionDep, user: OrgAdmin, request: Request
) -> TeamOut:
    team = Team(
        org_id=user.org_id,
        name=body.name.strip(),
        slug=await _unique_slug(session, user.org_id, body.name),
        description=body.description,
    )
    session.add(team)
    await session.flush()
    session.add(TeamMembership(user_id=user.id, team_id=team.id, role=TeamRole.team_admin))
    record_audit(
        session,
        action="team.created",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="team",
        target_id=team.id,
        ip=client_ip(request),
        meta={"name": team.name},
    )
    await session.flush()
    return await _team_out(session, team, user)


@router.get("/{team_id}", response_model=TeamOut)
async def get_team(team: TeamMember, session: SessionDep, user: CurrentUser) -> TeamOut:
    return await _team_out(session, team, user)


@router.patch("/{team_id}", response_model=TeamOut)
async def update_team(
    body: TeamUpdate, team: TeamAdmin, session: SessionDep, user: CurrentUser, request: Request
) -> TeamOut:
    if body.name is not None:
        team.name = body.name.strip()
    if body.description is not None:
        team.description = body.description
    record_audit(
        session,
        action="team.updated",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="team",
        target_id=team.id,
        ip=client_ip(request),
        meta=body.model_dump(exclude_none=True),
    )
    return await _team_out(session, team, user)


@router.delete("/{team_id}", response_model=Message)
async def delete_team(
    team_id: str, session: SessionDep, user: OrgAdmin, request: Request
) -> Message:
    team = await session.get(Team, team_id)
    if team is None or team.org_id != user.org_id:
        raise NotFoundError("Team not found")
    record_audit(
        session,
        action="team.deleted",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="team",
        target_id=team.id,
        ip=client_ip(request),
        meta={"name": team.name},
    )
    await session.delete(team)
    return Message(message="Team deleted")


@router.get("/{team_id}/members", response_model=list[MemberOut])
async def list_members(team: TeamMember, session: SessionDep) -> list[MemberOut]:
    rows = await session.execute(
        select(TeamMembership, User)
        .join(User, User.id == TeamMembership.user_id)
        .where(TeamMembership.team_id == team.id)
        .order_by(User.name)
    )
    return [
        MemberOut(user_id=u.id, email=u.email, name=u.name, role=m.role, joined_at=m.created_at)
        for m, u in rows.all()
    ]


@router.post("/{team_id}/members", response_model=MemberOut, status_code=201)
async def add_member(
    body: MemberAdd, team: TeamAdmin, session: SessionDep, user: CurrentUser, request: Request
) -> MemberOut:
    target = await session.get(User, body.user_id)
    if target is None or target.org_id != team.org_id:
        raise NotFoundError("User not found")
    existing = await session.scalar(
        select(TeamMembership).where(
            TeamMembership.team_id == team.id, TeamMembership.user_id == target.id
        )
    )
    if existing:
        raise ConflictError("User is already a member")
    membership = TeamMembership(user_id=target.id, team_id=team.id, role=body.role)
    session.add(membership)
    record_audit(
        session,
        action="team.member_added",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="team",
        target_id=team.id,
        ip=client_ip(request),
        meta={"user_id": target.id, "role": body.role.value},
    )
    await session.flush()
    return MemberOut(
        user_id=target.id,
        email=target.email,
        name=target.name,
        role=membership.role,
        joined_at=membership.created_at,
    )


@router.patch("/{team_id}/members/{user_id}", response_model=MemberOut)
async def update_member(
    user_id: str,
    body: MemberUpdate,
    team: TeamAdmin,
    session: SessionDep,
    user: CurrentUser,
    request: Request,
) -> MemberOut:
    membership = await session.scalar(
        select(TeamMembership).where(
            TeamMembership.team_id == team.id, TeamMembership.user_id == user_id
        )
    )
    if membership is None:
        raise NotFoundError("Membership not found")
    if membership.role == TeamRole.team_admin and body.role != TeamRole.team_admin:
        admins = await session.scalar(
            select(func.count())
            .select_from(TeamMembership)
            .where(TeamMembership.team_id == team.id, TeamMembership.role == TeamRole.team_admin)
        )
        if int(admins or 0) <= 1 and not user.is_org_admin:
            raise ValidationError("A team needs at least one team admin")
    membership.role = body.role
    target = await session.get(User, user_id)
    assert target is not None
    record_audit(
        session,
        action="team.member_role_changed",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="team",
        target_id=team.id,
        ip=client_ip(request),
        meta={"user_id": user_id, "role": body.role.value},
    )
    return MemberOut(
        user_id=target.id,
        email=target.email,
        name=target.name,
        role=membership.role,
        joined_at=membership.created_at,
    )


@router.delete("/{team_id}/members/{user_id}", response_model=Message)
async def remove_member(
    user_id: str, team: TeamAdmin, session: SessionDep, user: CurrentUser, request: Request
) -> Message:
    membership = await session.scalar(
        select(TeamMembership).where(
            TeamMembership.team_id == team.id, TeamMembership.user_id == user_id
        )
    )
    if membership is None:
        raise NotFoundError("Membership not found")
    await session.delete(membership)
    record_audit(
        session,
        action="team.member_removed",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="team",
        target_id=team.id,
        ip=client_ip(request),
        meta={"user_id": user_id},
    )
    return Message(message="Member removed")
