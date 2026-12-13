"""OIDC sign-in endpoints (Phase 7). See meetmind/auth/oidc.py for the flow."""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Request, Response
from fastapi.responses import RedirectResponse

from meetmind.api.request_info import client_ip, user_agent
from meetmind.api.routers.auth import (
    REFRESH_COOKIE,
    _require_csrf_header,
    _set_refresh_cookie,
)
from meetmind.api.schemas.auth import TokenResponse
from meetmind.api.schemas.enterprise import AuthProviderOut, OidcExchange
from meetmind.api.serializers import user_out
from meetmind.audit.service import record_audit
from meetmind.auth import oidc
from meetmind.auth import service as auth_service
from meetmind.auth.deps import SessionDep
from meetmind.auth.rate_limit import RateLimited
from meetmind.auth.tokens import create_access_token
from meetmind.core.errors import AuthenticationError
from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings
from meetmind.db.models import User

log = get_logger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])


def _frontend(path: str, **params: str) -> str:
    base = get_settings().base_url.rstrip("/")
    query = f"?{urlencode(params)}" if params else ""
    return f"{base}{path}{query}"


def _set_cookie(response: Response, key: str, value: str, max_age: int) -> None:
    response.set_cookie(
        key=key,
        value=value,
        max_age=max_age,
        httponly=True,
        secure=get_settings().cookies_secure,
        samesite="lax",  # must survive the top-level redirect back from the provider
        path=oidc.COOKIE_PATH,
    )


@router.get("/providers", response_model=list[AuthProviderOut])
async def providers() -> list[AuthProviderOut]:
    return [
        AuthProviderOut(id=p.id, name=p.name, start_url=f"/api/v1/auth/oidc/{p.id}/start")
        for p in oidc.configured_providers().values()
    ]


@router.get(
    "/oidc/{provider_id}/start",
    include_in_schema=False,
    dependencies=[RateLimited("oidc_start", 20, 60)],
)
async def oidc_start(provider_id: str, next: str | None = None) -> RedirectResponse:  # noqa: A002
    try:
        provider = oidc.get_provider(provider_id)
        url, cookie = await oidc.build_start(provider, next)
    except oidc.OidcError as exc:
        return RedirectResponse(_frontend("/login", oidc_error=exc.code), status_code=303)
    response = RedirectResponse(url, status_code=303)
    _set_cookie(response, oidc.STATE_COOKIE, cookie, oidc.STATE_TTL_S)
    return response


@router.get(
    "/oidc/{provider_id}/callback",
    include_in_schema=False,
    dependencies=[RateLimited("oidc_callback", 20, 60)],
)
async def oidc_callback(
    provider_id: str,
    request: Request,
    session: SessionDep,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    ip = client_ip(request)
    try:
        provider = oidc.get_provider(provider_id)
        if error:
            raise oidc.OidcError("cancelled", "Sign-in was cancelled at the provider")
        stored = oidc.read_state_cookie(request.cookies.get(oidc.STATE_COOKIE), provider.id, state)
        if not code:
            raise oidc.OidcError("code_missing", "The provider returned no authorization code")
        tokens = await oidc.exchange_code(provider, code, str(stored["v"]))
        claims = await oidc.verify_id_token(provider, str(tokens["id_token"]), str(stored["n"]))
        identity = oidc.identity_from_claims(provider, claims)
        user, how = await oidc.resolve_user(session, identity)
        login_code, binding = await oidc.store_login_code(user.id)
    except oidc.OidcError as exc:
        await session.rollback()
        record_audit(
            session,
            action="auth.login_failed",
            org_id=None,
            actor_user_id=None,
            ip=ip,
            meta={"method": "oidc", "provider": provider_id, "reason": exc.code},
        )
        await session.commit()
        response = RedirectResponse(_frontend("/login", oidc_error=exc.code), status_code=303)
        response.delete_cookie(oidc.STATE_COOKIE, path=oidc.COOKIE_PATH)
        return response
    except Exception as exc:  # noqa: BLE001 (e.g. Redis down: fail the sign-in, not the page)
        await session.rollback()
        log.error("oidc.callback_failed", provider=provider_id, error=str(exc))
        return RedirectResponse(_frontend("/login", oidc_error="server_error"), status_code=303)

    record_audit(
        session,
        action="auth.login",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
        ip=ip,
        meta={"method": "oidc", "provider": provider.id, "link": how},
    )
    if how == "provisioned":
        record_audit(
            session,
            action="user.provisioned_oidc",
            org_id=user.org_id,
            actor_user_id=user.id,
            target_type="user",
            target_id=user.id,
            ip=ip,
            meta={"provider": provider.id, "email": user.email},
        )
    # A previous session in this browser (possibly another account) ends here.
    old_refresh = request.cookies.get(REFRESH_COOKIE)
    if old_refresh:
        await auth_service.revoke_refresh_token(session, old_refresh)
    params = {"oidc_code": login_code}
    if stored.get("r") and stored["r"] != "/":
        params["next"] = str(stored["r"])
    response = RedirectResponse(_frontend("/login", **params), status_code=303)
    response.delete_cookie(oidc.STATE_COOKIE, path=oidc.COOKIE_PATH)
    response.delete_cookie(REFRESH_COOKIE, path="/api/v1/auth")
    _set_cookie(response, oidc.BIND_COOKIE, binding, oidc.CODE_TTL_S * 2)
    return response


@router.post(
    "/oidc/exchange",
    response_model=TokenResponse,
    dependencies=[RateLimited("oidc_exchange", 20, 60)],
)
async def oidc_exchange(
    body: OidcExchange, session: SessionDep, request: Request, response: Response
) -> TokenResponse:
    _require_csrf_header(request)
    try:
        user_id = await oidc.redeem_login_code(body.code, request.cookies.get(oidc.BIND_COOKIE))
    except oidc.OidcError as exc:
        raise AuthenticationError(exc.message) from exc
    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("Account unavailable")
    refresh = await auth_service.issue_refresh_token(
        session, user, user_agent=user_agent(request), ip=client_ip(request)
    )
    _set_refresh_cookie(response, refresh)
    response.delete_cookie(oidc.BIND_COOKIE, path=oidc.COOKIE_PATH)
    access, expires_in = create_access_token(user.id, user.org_id, user.is_org_admin)
    return TokenResponse(
        access_token=access, expires_in=expires_in, user=await user_out(session, user)
    )
