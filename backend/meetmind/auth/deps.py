"""FastAPI dependencies for authentication and role checks."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from datetime import timedelta
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.auth import api_keys
from meetmind.auth.api_keys import looks_like_api_key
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
    if looks_like_api_key(token):
        if credentials is None:
            # Keys only travel in the Authorization header, never in URLs (logs, history).
            raise AuthenticationError("Send API keys as 'Authorization: Bearer <key>'")
        return await _authenticate_api_key(request, session, token)
    claims = decode_access_token(token)
    user = await session.get(User, claims.user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("Account unavailable")
    request.state.user = user
    return user


async def _authenticate_api_key(request: Request, session: AsyncSession, token: str) -> User:
    """API key auth (Phase 7): rate-limited per IP on failures, audited, scope-checked."""
    from meetmind.api.request_info import client_ip
    from meetmind.audit.service import record_audit
    from meetmind.core.errors import RateLimitedError

    ip = client_ip(request)
    if await api_keys.failures_exceeded(ip):
        raise RateLimitedError("Too many attempts, try again shortly")
    try:
        user, key, previous_use = await api_keys.authenticate_api_key(session, token, ip=ip)
    except AuthenticationError:
        await api_keys.note_failure(ip)
        parsed = api_keys.parse_api_key(token)
        record_audit(
            session,
            action="auth.api_key_failed",
            org_id=None,
            actor_user_id=None,
            ip=ip,
            meta={"prefix": parsed[0] if parsed else None, "path": request.url.path},
        )
        await session.commit()
        raise
    if not api_keys.scope_allows(key.scope, request.method):
        raise PermissionDeniedError("This API key is read-only")
    if await api_keys.use_audit_due(key.id, previous_use, key.last_used_at, _USE_AUDIT_GAP):
        record_audit(
            session,
            action="auth.api_key_used",
            org_id=user.org_id,
            actor_user_id=user.id,
            target_type="api_key",
            target_id=key.id,
            ip=ip,
            meta={"prefix": key.prefix, "path": request.url.path, "method": request.method},
        )
    request.state.user = user
    request.state.api_key = key
    return user


_USE_AUDIT_GAP = timedelta(hours=1)  # one "api_key_used" audit row per key per hour of use


CurrentUser = Annotated[User, Depends(get_current_user)]


async def require_interactive_user(request: Request, user: CurrentUser) -> User:
    """Reject API-key authentication (key management must come from a signed-in session)."""
    if getattr(request.state, "api_key", None) is not None:
        raise PermissionDeniedError("This action requires a signed-in session, not an API key")
    return user


InteractiveUser = Annotated[User, Depends(require_interactive_user)]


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
