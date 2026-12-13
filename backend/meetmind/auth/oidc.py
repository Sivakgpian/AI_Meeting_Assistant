"""OpenID Connect sign-in with Google and Microsoft (authorization code flow + PKCE).

Flow:
1. `/auth/oidc/{provider}/start` creates state, nonce and a PKCE verifier, stores them in a
   short-lived signed cookie (HS256 JWT, SameSite=Lax so it survives the provider's redirect),
   and redirects to the provider.
2. `/auth/oidc/{provider}/callback` checks the state against the cookie, redeems the code at the
   token endpoint (request built with authlib's RFC 6749 helpers, sent with httpx, PKCE
   verifier included), verifies the ID token (joserfc, authlib's JOSE library: signature
   against the provider's JWKS, issuer, audience, expiry, nonce; verified email), links the
   identity to a user, and redirects to the SPA with a one-time code (60 s, single use, bound to
   the browser by a cookie). No token ever appears in a URL.
3. The SPA posts the code to `/auth/oidc/exchange`, which issues the same session as a password
   login (rotating refresh cookie + access token).
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any

import httpx
import jwt as pyjwt
from authlib.oauth2.rfc6749.parameters import prepare_token_request
from authlib.oauth2.rfc7636 import create_s256_code_challenge
from joserfc import jwt as jose_jwt
from joserfc.jwk import KeySet
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.auth.service import get_single_org, normalize_email
from meetmind.core.crypto import constant_time_equal, hash_token
from meetmind.core.logging import get_logger
from meetmind.core.settings import Settings, get_settings
from meetmind.db.base import utcnow
from meetmind.db.models import AuthIdentity, AuthProvider, User

log = get_logger(__name__)

STATE_COOKIE = "mm_oidc"
BIND_COOKIE = "mm_oidc_bind"
COOKIE_PATH = "/api/v1/auth/oidc"
STATE_TTL_S = 600
CODE_TTL_S = 60
_DISCOVERY_TTL_S = 3600
_MS_CONSUMER_TENANT = "9188040d-6c67-4c5b-b112-36a304b66dad"
_GUID = re.compile(r"^[0-9a-fA-F-]{36}$")

# Tests replace this with httpx.MockTransport; production uses the default network transport.
_transport: httpx.AsyncBaseTransport | None = None
_cache: dict[str, tuple[float, dict[str, Any]]] = {}


class OidcError(Exception):
    """Sign-in failure with a stable code the SPA maps to a message."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ProviderConfig:
    id: str
    name: str
    client_id: str
    client_secret: str
    discovery_url: str
    tenant: str | None = None


@dataclass(frozen=True)
class OidcIdentity:
    provider: str
    issuer: str
    subject: str
    email: str
    name: str


def configured_providers(settings: Settings | None = None) -> dict[str, ProviderConfig]:
    settings = settings or get_settings()
    providers: dict[str, ProviderConfig] = {}
    if settings.oidc_google_client_id and settings.oidc_google_client_secret:
        providers["google"] = ProviderConfig(
            id="google",
            name="Google",
            client_id=settings.oidc_google_client_id,
            client_secret=settings.oidc_google_client_secret,
            discovery_url="https://accounts.google.com/.well-known/openid-configuration",
        )
    if settings.oidc_microsoft_client_id and settings.oidc_microsoft_client_secret:
        tenant = settings.oidc_microsoft_tenant.strip() or "organizations"
        providers["microsoft"] = ProviderConfig(
            id="microsoft",
            name="Microsoft",
            client_id=settings.oidc_microsoft_client_id,
            client_secret=settings.oidc_microsoft_client_secret,
            discovery_url=(
                f"https://login.microsoftonline.com/{tenant}/v2.0/.well-known/openid-configuration"
            ),
            tenant=tenant,
        )
    return providers


def get_provider(provider_id: str) -> ProviderConfig:
    provider = configured_providers().get(provider_id)
    if provider is None:
        raise OidcError("provider_unavailable", "This sign-in provider is not configured")
    return provider


def redirect_uri(provider_id: str) -> str:
    return f"{get_settings().base_url.rstrip('/')}/api/v1/auth/oidc/{provider_id}/callback"


def _http() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=10.0, transport=_transport, follow_redirects=False)


async def _get_json(url: str, *, force: bool = False) -> dict[str, Any]:
    cached = _cache.get(url)
    if cached and not force and time.monotonic() - cached[0] < _DISCOVERY_TTL_S:
        return cached[1]
    try:
        async with _http() as client:
            res = await client.get(url)
            res.raise_for_status()
            data = res.json()
    except (httpx.HTTPError, ValueError) as exc:
        log.error("oidc.fetch_failed", url=url, error=str(exc))
        raise OidcError(
            "provider_unreachable", "The sign-in provider could not be reached"
        ) from exc
    if not isinstance(data, dict):
        raise OidcError("provider_unreachable", "Unexpected response from the sign-in provider")
    _cache[url] = (time.monotonic(), data)
    return data


async def discovery(provider: ProviderConfig) -> dict[str, Any]:
    doc = await _get_json(provider.discovery_url)
    for key in ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not doc.get(key):
            raise OidcError("provider_unreachable", f"Provider metadata lacks {key}")
    return doc


# --- Start ------------------------------------------------------------------------------------


def _state_key() -> bytes:
    return hashlib.sha256(f"oidc-state:{get_settings().secret_key}".encode()).digest()


def safe_next(value: str | None) -> str:
    """Only same-site relative paths are allowed as the post-login destination."""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    # Browsers drop tabs/newlines inside URLs, so "/\t/evil.example" would become "//evil...".
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        return "/"
    return value[:500]


async def build_start(provider: ProviderConfig, next_path: str | None) -> tuple[str, str]:
    """Return (authorization URL, signed state cookie value)."""
    doc = await discovery(provider)
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    cookie = pyjwt.encode(
        {
            "p": provider.id,
            "s": state,
            "n": nonce,
            "v": verifier,
            "r": safe_next(next_path),
            "exp": int(time.time()) + STATE_TTL_S,
        },
        _state_key(),
        algorithm="HS256",
    )
    params = {
        "client_id": provider.client_id,
        "response_type": "code",
        "scope": "openid email profile",
        "redirect_uri": redirect_uri(provider.id),
        "state": state,
        "nonce": nonce,
        "code_challenge": create_s256_code_challenge(verifier),
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    url = str(httpx.URL(doc["authorization_endpoint"]).copy_merge_params(params))
    return url, cookie


def read_state_cookie(cookie: str | None, provider_id: str, state: str | None) -> dict[str, Any]:
    if not cookie:
        raise OidcError("state_missing", "Sign-in session expired; please try again")
    try:
        data = pyjwt.decode(
            cookie, _state_key(), algorithms=["HS256"], options={"require": ["exp"]}
        )
    except pyjwt.PyJWTError as exc:
        raise OidcError("state_invalid", "Sign-in session expired; please try again") from exc
    if data.get("p") != provider_id or not state or not constant_time_equal(str(data["s"]), state):
        raise OidcError("state_invalid", "Sign-in request did not match; please try again")
    return data


# --- Callback ---------------------------------------------------------------------------------


async def exchange_code(provider: ProviderConfig, code: str, verifier: str) -> dict[str, Any]:
    """Redeem the authorization code (RFC 6749 4.1.3 + PKCE, client_secret_post)."""
    doc = await discovery(provider)
    body = prepare_token_request(
        "authorization_code",
        code=code,
        redirect_uri=redirect_uri(provider.id),
        code_verifier=verifier,
        client_id=provider.client_id,
        client_secret=provider.client_secret,
    )
    try:
        async with _http() as client:
            res = await client.post(
                doc["token_endpoint"],
                content=body,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
            )
        token = res.json()
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("oidc.token_exchange_failed", provider=provider.id, error=str(exc))
        raise OidcError("token_exchange_failed", "The sign-in provider rejected the code") from exc
    if res.status_code != 200 or not isinstance(token, dict):
        reason = token.get("error") if isinstance(token, dict) else res.status_code
        log.warning("oidc.token_exchange_failed", provider=provider.id, error=str(reason))
        raise OidcError("token_exchange_failed", "The sign-in provider rejected the code")
    if not token.get("id_token"):
        raise OidcError("token_exchange_failed", "The provider returned no ID token")
    return dict(token)


def _expected_issuer(provider: ProviderConfig, doc_issuer: str, claims: dict[str, Any]) -> str:
    # Microsoft's multi-tenant metadata uses an "{tenantid}" placeholder in the issuer.
    if "{tenantid}" in doc_issuer:
        tid = str(claims.get("tid") or "")
        if not _GUID.match(tid):
            raise OidcError("token_invalid", "ID token has no tenant")
        return doc_issuer.replace("{tenantid}", tid)
    return doc_issuer


async def verify_id_token(provider: ProviderConfig, id_token: str, nonce: str) -> dict[str, Any]:
    doc = await discovery(provider)
    decoded = None
    for force in (False, True):  # refetch JWKS once (key rotation)
        jwks = await _get_json(doc["jwks_uri"], force=force)
        try:
            key_set = KeySet.import_key_set(jwks)  # type: ignore[arg-type]
            decoded = jose_jwt.decode(id_token, key_set, algorithms=["RS256"])
            break
        except Exception as exc:  # noqa: BLE001 (bad signature, unknown kid, malformed)
            if force:
                log.warning("oidc.id_token_signature_invalid", provider=provider.id, error=str(exc))
                raise OidcError("token_invalid", "ID token signature is invalid") from exc
    assert decoded is not None
    claims = dict(decoded.claims)
    issuer = _expected_issuer(provider, str(doc["issuer"]), claims)
    issuers = [issuer]
    if issuer == "https://accounts.google.com":
        issuers.append("accounts.google.com")
    registry = jose_jwt.JWTClaimsRegistry(
        leeway=60,
        iss={"essential": True, "values": issuers},
        aud={"essential": True, "value": provider.client_id},
        sub={"essential": True},
        exp={"essential": True},
        nonce={"essential": True, "value": nonce},
    )
    try:
        registry.validate(claims)
    except Exception as exc:  # noqa: BLE001 (joserfc claim errors)
        log.warning("oidc.id_token_claims_invalid", provider=provider.id, error=str(exc))
        raise OidcError("token_invalid", "ID token is not valid for this application") from exc
    aud = claims.get("aud")
    if isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != provider.client_id:
        raise OidcError("token_invalid", "ID token was issued to another application")
    return claims


def _truthy(value: object) -> bool:
    return value is True or (isinstance(value, str) and value.lower() == "true")


def identity_from_claims(provider: ProviderConfig, claims: dict[str, Any]) -> OidcIdentity:
    settings = get_settings()
    if provider.id == "google":
        email = str(claims.get("email") or "")
        verified = _truthy(claims.get("email_verified"))
    else:
        email = str(claims.get("email") or claims.get("preferred_username") or "")
        tid = str(claims.get("tid") or "")
        single_tenant = bool(provider.tenant and _GUID.match(provider.tenant))
        # Microsoft does not verify the email claim for every tenant (the "nOAuth" issue): trust
        # it only when the tenant asserts domain ownership (xms_edov), the provider says it is
        # verified, or sign-in is restricted to one configured tenant whose admins own it.
        verified = (
            _truthy(claims.get("email_verified"))
            or _truthy(claims.get("xms_edov"))
            or (single_tenant and tid.lower() == (provider.tenant or "").lower())
        )
        if tid == _MS_CONSUMER_TENANT:
            raise OidcError("account_not_allowed", "Personal Microsoft accounts are not allowed")
    email = normalize_email(email)
    if not email or "@" not in email:
        raise OidcError("email_missing", "The provider did not return an email address")
    if not verified:
        raise OidcError("email_unverified", "Your email address is not verified by the provider")
    domain = email.rsplit("@", 1)[1]
    if settings.oidc_allowed_domains and domain not in settings.oidc_allowed_domains:
        raise OidcError("domain_not_allowed", "Your email domain is not allowed to sign in")
    name = str(claims.get("name") or email.split("@", 1)[0])[:200]
    return OidcIdentity(
        provider=provider.id,
        issuer=str(claims["iss"]),
        subject=str(claims["sub"]),
        email=email,
        name=name,
    )


async def resolve_user(session: AsyncSession, identity: OidcIdentity) -> tuple[User, str]:
    """Return (user, how) where how is linked | matched | provisioned."""
    link = await session.scalar(
        select(AuthIdentity).where(
            AuthIdentity.provider == AuthProvider.oidc,
            AuthIdentity.issuer == identity.issuer,
            AuthIdentity.provider_subject == identity.subject,
        )
    )
    how = "linked"
    if link is not None:
        user = await session.get(User, link.user_id)
        if user is None:
            raise OidcError("not_invited", "No MeetMind account is linked to this sign-in")
    else:
        org = await get_single_org(session)
        found = await session.scalar(
            select(User).where(User.org_id == org.id, User.email == identity.email)
        )
        if found is None:
            if not get_settings().oidc_auto_provision:
                raise OidcError(
                    "not_invited", "No MeetMind account uses this email; ask an admin to invite you"
                )
            found = User(org_id=org.id, email=identity.email, name=identity.name)
            session.add(found)
            await session.flush()
            how = "provisioned"
        else:
            how = "matched"
        user = found
        session.add(
            AuthIdentity(
                user_id=user.id,
                provider=AuthProvider.oidc,
                issuer=identity.issuer,
                provider_subject=identity.subject,
            )
        )
    if not user.is_active:
        raise OidcError("account_disabled", "This account is disabled")
    user.last_login_at = utcnow()
    await session.flush()
    return user, how


# --- One-time code (Redis, 60 s, single use, bound to the browser) ---------------------------


def _code_key(code: str) -> str:
    return f"oidc:code:{hash_token(code)}"


async def store_login_code(user_id: str) -> tuple[str, str]:
    """Return (code, browser binding value)."""
    from meetmind.core.redis import get_redis

    code = secrets.token_urlsafe(32)
    binding = secrets.token_urlsafe(32)
    payload = json.dumps({"u": user_id, "b": hash_token(binding)})
    await get_redis().set(_code_key(code), payload, ex=CODE_TTL_S)
    return code, binding


async def redeem_login_code(code: str, binding: str | None) -> str:
    """Return the user id for a valid code; the code is consumed whatever the outcome."""
    from meetmind.core.redis import get_redis

    raw = await get_redis().getdel(_code_key(code))
    if not raw:
        raise OidcError("code_invalid", "Sign-in link expired; please sign in again")
    data = json.loads(raw)
    if not binding or not constant_time_equal(str(data.get("b", "")), hash_token(binding)):
        raise OidcError("code_invalid", "Sign-in must be completed in the same browser")
    return str(data["u"])
