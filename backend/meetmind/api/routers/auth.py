"""Setup, login, refresh, logout, registration and invite acceptance."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from meetmind import __version__
from meetmind.api.request_info import client_ip, user_agent
from meetmind.api.schemas.auth import (
    AcceptInviteRequest,
    ChangePasswordRequest,
    InvitePreview,
    LoginRequest,
    MeResponse,
    OrgOut,
    RegisterRequest,
    SetupRequest,
    SetupStatus,
    TokenResponse,
)
from meetmind.api.schemas.common import Message
from meetmind.api.serializers import user_out
from meetmind.audit.service import record_audit
from meetmind.auth import service as auth_service
from meetmind.auth.deps import CurrentUser, SessionDep
from meetmind.auth.passwords import hash_password, validate_password_strength, verify_password
from meetmind.auth.rate_limit import RateLimited
from meetmind.auth.tokens import create_access_token
from meetmind.core.errors import AuthenticationError, PermissionDeniedError, ValidationError
from meetmind.core.settings import get_settings
from meetmind.db.models import Organization, Team, User

router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_COOKIE = "mm_refresh"
CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "MeetMind"


def _set_refresh_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=REFRESH_COOKIE,
        value=token,
        max_age=settings.refresh_token_ttl_s,
        httponly=True,
        secure=settings.cookies_secure,
        samesite="strict",
        path="/api/v1/auth",
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(key=REFRESH_COOKIE, path="/api/v1/auth")


def _require_csrf_header(request: Request) -> None:
    if request.headers.get(CSRF_HEADER) != CSRF_VALUE:
        raise PermissionDeniedError("Missing anti-CSRF header")


async def _token_response(
    session: SessionDep, request: Request, response: Response, user: User
) -> TokenResponse:
    refresh = await auth_service.issue_refresh_token(
        session, user, user_agent=user_agent(request), ip=client_ip(request)
    )
    _set_refresh_cookie(response, refresh)
    access, expires_in = create_access_token(user.id, user.org_id, user.is_org_admin)
    return TokenResponse(
        access_token=access, expires_in=expires_in, user=await user_out(session, user)
    )


@router.get("/setup", response_model=SetupStatus)
async def setup_status(session: SessionDep) -> SetupStatus:
    return SetupStatus(
        needs_setup=not await auth_service.is_setup_complete(session),
        allow_registration=get_settings().allow_registration,
        version=__version__,
    )


@router.post("/setup", response_model=TokenResponse, dependencies=[RateLimited("setup", 5, 300)])
async def setup(
    body: SetupRequest, session: SessionDep, request: Request, response: Response
) -> TokenResponse:
    org, user = await auth_service.create_first_admin(
        session,
        org_name=body.org_name,
        email=body.email,
        name=body.name,
        password=body.password,
    )
    record_audit(
        session,
        action="setup.completed",
        org_id=org.id,
        actor_user_id=user.id,
        target_type="organization",
        target_id=org.id,
        ip=client_ip(request),
    )
    return await _token_response(session, request, response, user)


@router.post(
    "/register", response_model=TokenResponse, dependencies=[RateLimited("register", 10, 3600)]
)
async def register(
    body: RegisterRequest, session: SessionDep, request: Request, response: Response
) -> TokenResponse:
    user = await auth_service.register_user(
        session, email=body.email, name=body.name, password=body.password
    )
    record_audit(
        session,
        action="user.registered",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
        ip=client_ip(request),
    )
    return await _token_response(session, request, response, user)


@router.post("/login", response_model=TokenResponse, dependencies=[RateLimited("login", 10, 60)])
async def login(
    body: LoginRequest, session: SessionDep, request: Request, response: Response
) -> TokenResponse:
    try:
        user = await auth_service.authenticate(session, email=body.email, password=body.password)
    except AuthenticationError:
        record_audit(
            session,
            action="auth.login_failed",
            org_id=None,
            actor_user_id=None,
            ip=client_ip(request),
            meta={"email": auth_service.normalize_email(body.email)},
        )
        await session.commit()
        raise
    record_audit(
        session,
        action="auth.login",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
        ip=client_ip(request),
    )
    return await _token_response(session, request, response, user)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(session: SessionDep, request: Request, response: Response) -> TokenResponse:
    _require_csrf_header(request)
    token = request.cookies.get(REFRESH_COOKIE)
    if not token:
        raise AuthenticationError("No session")
    try:
        result = await auth_service.rotate_refresh_token(
            session, token, user_agent=user_agent(request), ip=client_ip(request)
        )
    except AuthenticationError:
        await session.commit()  # persist reuse-detection revocations
        _clear_refresh_cookie(response)
        raise
    _set_refresh_cookie(response, result.token)
    access, expires_in = create_access_token(
        result.user.id, result.user.org_id, result.user.is_org_admin
    )
    return TokenResponse(
        access_token=access, expires_in=expires_in, user=await user_out(session, result.user)
    )


@router.post("/logout", response_model=Message)
async def logout(session: SessionDep, request: Request, response: Response) -> Message:
    _require_csrf_header(request)
    token = request.cookies.get(REFRESH_COOKIE)
    if token:
        await auth_service.revoke_refresh_token(session, token)
    _clear_refresh_cookie(response)
    return Message(message="Signed out")


@router.get("/me", response_model=MeResponse)
async def me(session: SessionDep, user: CurrentUser) -> MeResponse:
    org = await session.get(Organization, user.org_id)
    assert org is not None
    return MeResponse(user=await user_out(session, user), organization=OrgOut.model_validate(org))


@router.post("/password", response_model=Message)
async def change_password(
    body: ChangePasswordRequest, session: SessionDep, user: CurrentUser, request: Request
) -> Message:
    if not verify_password(user.password_hash, body.current_password):
        raise AuthenticationError("Current password is incorrect")
    if error := validate_password_strength(body.new_password):
        raise ValidationError(error)
    user.password_hash = hash_password(body.new_password)
    await auth_service.revoke_all_sessions(session, user.id)
    record_audit(
        session,
        action="auth.password_changed",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
        ip=client_ip(request),
    )
    return Message(message="Password updated; other sessions were signed out")


@router.get("/invites/{token}", response_model=InvitePreview)
async def invite_preview(token: str, session: SessionDep) -> InvitePreview:
    invite = await auth_service.get_valid_invite(session, token)
    org = await session.get(Organization, invite.org_id)
    team = await session.get(Team, invite.team_id) if invite.team_id else None
    return InvitePreview(
        email=invite.email,
        org_name=org.name if org else "",
        team_name=team.name if team else None,
        expires_at=invite.expires_at,
    )


@router.post(
    "/invites/{token}/accept",
    response_model=TokenResponse,
    dependencies=[RateLimited("invite_accept", 10, 600)],
)
async def invite_accept(
    token: str,
    body: AcceptInviteRequest,
    session: SessionDep,
    request: Request,
    response: Response,
) -> TokenResponse:
    user = await auth_service.accept_invite(
        session, token=token, name=body.name, password=body.password
    )
    record_audit(
        session,
        action="invite.accepted",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
        ip=client_ip(request),
    )
    return await _token_response(session, request, response, user)
