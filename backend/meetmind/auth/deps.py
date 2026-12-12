"""FastAPI dependencies for authentication and role checks."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.auth.tokens import decode_access_token
from meetmind.core.errors import AuthenticationError, NotFoundError, PermissionDeniedError
from meetmind.db.models import Team, TeamMembership, TeamRole, User
from meetmind.db.session import get_session

_bearer = HTTPBearer(auto_error=False)

SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def get_current_user(
    request: Request,
    session: SessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    token = credentials.credentials if credentials else request.query_params.get("token")
    if not token:
        raise AuthenticationError("Sign in required")
    claims = decode_access_token(token)
    user = await session.get(User, claims.user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("Account unavailable")
    request.state.user = user
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def require_org_admin(user: CurrentUser) -> User:
    if not user.is_org_admin:
        raise PermissionDeniedError("Organization admin required")
    return user


OrgAdmin = Annotated[User, Depends(require_org_admin)]


async def get_team_for_user(session: AsyncSession, user: User, team_id: str) -> Team:
    team = await session.get(Team, team_id)
    if team is None or team.org_id != user.org_id:
        raise NotFoundError("Team not found")
    return team


async def get_team_role(session: AsyncSession, user: User, team_id: str) -> TeamRole | None:
    membership = await session.scalar(
        select(TeamMembership).where(
            TeamMembership.user_id == user.id, TeamMembership.team_id == team_id
        )
    )
    return membership.role if membership else None


def require_team_role(
    minimum: TeamRole,
) -> Callable[[str, AsyncSession, User], Coroutine[Any, Any, Team]]:
    """Dependency factory: the path must contain `team_id`. Org admins always pass."""

    async def dependency(team_id: str, session: SessionDep, user: CurrentUser) -> Team:
        team = await get_team_for_user(session, user, team_id)
        if user.is_org_admin:
            return team
        role = await get_team_role(session, user, team_id)
        if role is None:
            raise PermissionDeniedError("Not a member of this team")
        if minimum == TeamRole.team_admin and role != TeamRole.team_admin:
            raise PermissionDeniedError("Team admin required")
        return team

    return dependency


TeamMember = Annotated[Team, Depends(require_team_role(TeamRole.member))]
TeamAdmin = Annotated[Team, Depends(require_team_role(TeamRole.team_admin))]
