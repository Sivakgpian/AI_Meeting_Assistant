"""Personal API keys: `mm_<prefix>_<secret>`.

The prefix (8 lowercase alphanumerics) is stored in clear for lookup; the full key is stored only
as HMAC-SHA256 keyed with a value derived from MM_SECRET_KEY, so a database dump alone cannot be
used to forge or brute-force keys. Keys act as their owning user (same org, same permissions);
`read` keys are limited to safe HTTP methods.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import string
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.core.errors import AuthenticationError
from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings
from meetmind.db.base import utcnow
from meetmind.db.models import ApiKey, ApiKeyScope, User

log = get_logger(__name__)

KEY_PREFIX = "mm_"
PREFIX_LENGTH = 8
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_ALPHABET = string.ascii_lowercase + string.digits
# last_used_at is written at most this often per key (avoids a write on every request).
LAST_USED_RESOLUTION_S = 60


def looks_like_api_key(token: str) -> bool:
    return token.startswith(KEY_PREFIX)


def _hmac_key() -> bytes:
    return hashlib.sha256(f"api-key:{get_settings().secret_key}".encode()).digest()


def hash_api_key(full_key: str) -> str:
    return hmac.new(_hmac_key(), full_key.encode("utf-8"), hashlib.sha256).hexdigest()


def parse_api_key(full_key: str) -> tuple[str, str] | None:
    """Split `mm_<prefix>_<secret>` into (prefix, secret); None when malformed."""
    if not full_key.startswith(KEY_PREFIX):
        return None
    rest = full_key[len(KEY_PREFIX) :]
    prefix, sep, secret = rest.partition("_")
    if not sep or len(prefix) != PREFIX_LENGTH or not secret or len(secret) < 20:
        return None
    if any(c not in _ALPHABET for c in prefix):
        return None
    return prefix, secret


def generate_api_key() -> tuple[str, str]:
    """Return (prefix, full_key)."""
    prefix = "".join(secrets.choice(_ALPHABET) for _ in range(PREFIX_LENGTH))
    return prefix, f"{KEY_PREFIX}{prefix}_{secrets.token_urlsafe(32)}"


@dataclass(frozen=True)
class CreatedApiKey:
    row: ApiKey
    key: str  # plaintext, returned once


async def create_api_key(
    session: AsyncSession,
    *,
    user: User,
    name: str,
    scope: ApiKeyScope,
    expires_in_days: int | None,
) -> CreatedApiKey:
    for _ in range(5):  # prefix collisions are astronomically unlikely; retry anyway
        prefix, full_key = generate_api_key()
        clash = await session.scalar(select(ApiKey.id).where(ApiKey.prefix == prefix))
        if clash is None:
            break
    row = ApiKey(
        org_id=user.org_id,
        user_id=user.id,
        name=name.strip(),
        prefix=prefix,
        key_hash=hash_api_key(full_key),
        scope=scope.value,
        expires_at=utcnow() + timedelta(days=expires_in_days) if expires_in_days else None,
    )
    session.add(row)
    await session.flush()
    return CreatedApiKey(row=row, key=full_key)


def key_is_active(row: ApiKey, now: datetime) -> bool:
    if row.revoked_at is not None:
        return False
    return row.expires_at is None or row.expires_at > now


async def authenticate_api_key(
    session: AsyncSession, full_key: str, *, ip: str | None
) -> tuple[User, ApiKey, datetime | None]:
    """Resolve a key to (user, key row, previous last_used_at). Raises AuthenticationError."""
    parsed = parse_api_key(full_key)
    if parsed is None:
        raise AuthenticationError("Invalid API key")
    prefix, _ = parsed
    row = await session.scalar(select(ApiKey).where(ApiKey.prefix == prefix))
    # Compare even when the row is missing so timing does not reveal valid prefixes.
    expected = row.key_hash if row else hash_api_key("mm_missing_key_placeholder_value")
    if not hmac.compare_digest(expected, hash_api_key(full_key)) or row is None:
        raise AuthenticationError("Invalid API key")
    now = utcnow()
    if not key_is_active(row, now):
        raise AuthenticationError("API key revoked or expired")
    user = await session.get(User, row.user_id)
    if user is None or not user.is_active or user.org_id != row.org_id:
        raise AuthenticationError("Account unavailable")
    previous = row.last_used_at
    if previous is None or (now - previous).total_seconds() >= LAST_USED_RESOLUTION_S:
        row.last_used_at = now
        row.last_used_ip = ip
    return user, row, previous


def scope_allows(scope: str, method: str) -> bool:
    return scope == ApiKeyScope.write.value or method.upper() in SAFE_METHODS


async def use_audit_due(
    key_id: str, previous_use: datetime | None, last_used: datetime | None, gap: timedelta
) -> bool:
    """True at most once per `gap` per key (Redis SET NX EX), so continuous use still leaves
    one `auth.api_key_used` entry per hour. Without Redis: audit when the key was idle for
    `gap` (or never used)."""
    from meetmind.core.redis import get_redis

    try:
        return bool(
            await get_redis().set(
                f"audit:api_key_used:{key_id}", "1", nx=True, ex=int(gap.total_seconds())
            )
        )
    except Exception as exc:  # noqa: BLE001
        log.error("api_key.audit_guard_unavailable", error=str(exc))
    return previous_use is None or (last_used or previous_use) - previous_use >= gap


# --- Brute-force protection: failed key attempts per IP, same budget as password logins ------

FAILURE_LIMIT = 10
FAILURE_WINDOW_S = 60


def _failure_key(ip: str) -> str:
    return f"rl:api_key_fail:{ip}"


async def failures_exceeded(ip: str) -> bool:
    from meetmind.core.redis import get_redis

    try:
        count = await get_redis().get(_failure_key(ip))
    except Exception as exc:  # noqa: BLE001 (fail open like the login limiter)
        log.error("rate_limit.redis_unavailable", error=str(exc))
        return False
    return int(count or 0) >= FAILURE_LIMIT


async def note_failure(ip: str) -> None:
    from meetmind.core.redis import get_redis

    try:
        async with get_redis().pipeline(transaction=True) as pipe:
            pipe.incr(_failure_key(ip))
            pipe.expire(_failure_key(ip), FAILURE_WINDOW_S, nx=True)
            await pipe.execute()
    except Exception as exc:  # noqa: BLE001
        log.error("rate_limit.redis_unavailable", error=str(exc))
