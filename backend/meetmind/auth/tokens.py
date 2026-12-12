"""Short-lived JWT access tokens. Refresh tokens are opaque and live in the database."""

from __future__ import annotations

import time
from dataclasses import dataclass

import jwt

from meetmind.core.errors import AuthenticationError
from meetmind.core.ids import new_id
from meetmind.core.settings import get_settings

ALGORITHM = "HS256"


@dataclass(frozen=True)
class AccessClaims:
    user_id: str
    org_id: str
    is_org_admin: bool
    jti: str
    expires_at: int


def create_access_token(user_id: str, org_id: str, is_org_admin: bool) -> tuple[str, int]:
    settings = get_settings()
    now = int(time.time())
    expires_in = settings.access_token_ttl_s
    payload = {
        "sub": user_id,
        "org": org_id,
        "adm": is_org_admin,
        "typ": "access",
        "jti": new_id(),
        "iat": now,
        "exp": now + expires_in,
    }
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM), expires_in


def decode_access_token(token: str) -> AccessClaims:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[ALGORITHM],
            options={"require": ["sub", "org", "exp", "typ"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Access token expired") from exc
    except jwt.PyJWTError as exc:
        raise AuthenticationError("Invalid access token") from exc
    if payload.get("typ") != "access":
        raise AuthenticationError("Invalid token type")
    return AccessClaims(
        user_id=str(payload["sub"]),
        org_id=str(payload["org"]),
        is_org_admin=bool(payload.get("adm", False)),
        jti=str(payload.get("jti", "")),
        expires_at=int(payload["exp"]),
    )
