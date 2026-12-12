"""Build response models that need joined data."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.api.schemas.auth import TeamMembershipOut, UserOut
from meetmind.db.models import Team, TeamMembership, User


async def user_out(session: AsyncSession, user: User) -> UserOut:
    rows = await session.execute(
        select(TeamMembership.team_id, Team.name, TeamMembership.role)
        .join(Team, Team.id == TeamMembership.team_id)
        .where(TeamMembership.user_id == user.id)
        .order_by(Team.name)
    )
    teams = [
        TeamMembershipOut(team_id=team_id, team_name=name, role=role)
        for team_id, name, role in rows.all()
    ]
    base = UserOut.model_validate(user)
    return base.model_copy(update={"teams": teams})


async def users_out(session: AsyncSession, users: list[User]) -> list[UserOut]:
    if not users:
        return []
    ids = [u.id for u in users]
    rows = await session.execute(
        select(TeamMembership.user_id, TeamMembership.team_id, Team.name, TeamMembership.role)
        .join(Team, Team.id == TeamMembership.team_id)
        .where(TeamMembership.user_id.in_(ids))
        .order_by(Team.name)
    )
    by_user: dict[str, list[TeamMembershipOut]] = {}
    for user_id, team_id, name, role in rows.all():
        by_user.setdefault(user_id, []).append(
            TeamMembershipOut(team_id=team_id, team_name=name, role=role)
        )
    return [
        UserOut.model_validate(u).model_copy(update={"teams": by_user.get(u.id, [])}) for u in users
    ]
