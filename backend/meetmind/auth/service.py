"""Authentication and account lifecycle: first-run setup, login, refresh rotation, invites."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.auth.passwords import hash_password, validate_password_strength, verify_password
from meetmind.core.crypto import hash_token, random_token
from meetmind.core.errors import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    SetupRequiredError,
    ValidationError,
)
from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings
from meetmind.db.base import utcnow
from meetmind.db.models import (
    Invite,
    Organization,
    RefreshToken,
    Team,
    TeamMembership,
    TeamRole,
    User,
)

log = get_logger(__name__)


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:100] or "org"


def normalize_email(email: str) -> str:
    return email.strip().lower()


# --- Setup / registration -------------------------------------------------------------------


async def is_setup_complete(session: AsyncSession) -> bool:
    count = await session.scalar(select(func.count()).select_from(Organization))
    return bool(count)


async def get_single_org(session: AsyncSession) -> Organization:
    org = await session.scalar(select(Organization).order_by(Organization.created_at).limit(1))
    if org is None:
        raise SetupRequiredError("MeetMind has not been set up yet")
    return org


async def create_first_admin(
    session: AsyncSession, *, org_name: str, email: str, name: str, password: str
) -> tuple[Organization, User]:
    if await is_setup_complete(session):
        raise ConflictError("Setup has already been completed")
    if error := validate_password_strength(password):
        raise ValidationError(error)
    org = Organization(name=org_name.strip(), slug=slugify(org_name))
    session.add(org)
    await session.flush()
    user = User(
        org_id=org.id,
        email=normalize_email(email),
        name=name.strip(),
        password_hash=hash_password(password),
        is_org_admin=True,
        is_active=True,
    )
    session.add(user)
    await session.flush()
    log.info("setup.completed", org_id=org.id, user_id=user.id)
    return org, user


async def register_user(session: AsyncSession, *, email: str, name: str, password: str) -> User:
    if not get_settings().allow_registration:
        raise PermissionDeniedError("Public registration is disabled; ask an admin for an invite")
    if error := validate_password_strength(password):
        raise ValidationError(error)
    org = await get_single_org(session)
    email = normalize_email(email)
    existing = await session.scalar(select(User).where(User.org_id == org.id, User.email == email))
    if existing:
        raise ConflictError("An account with this email already exists")
    user = User(
        org_id=org.id, email=email, name=name.strip(), password_hash=hash_password(password)
    )
    session.add(user)
    await session.flush()
    return user


# --- Login ------------------------------------------------------------------------------------


async def authenticate(session: AsyncSession, *, email: str, password: str) -> User:
    email = normalize_email(email)
    user = await session.scalar(select(User).where(User.email == email))
    # Always run the hash check to keep timing similar for unknown users.
    ok = verify_password(user.password_hash if user else None, password)
    if user is None or not ok:
        raise AuthenticationError("Invalid email or password")
    if not user.is_active:
        raise AuthenticationError("This account is disabled")
    user.last_login_at = utcnow()
    return user


# --- Refresh tokens (opaque, hashed at rest, rotated on use, reuse-detected) ------------------


@dataclass(frozen=True)
class RefreshResult:
    user: User
    token: str


async def issue_refresh_token(
    session: AsyncSession, user: User, *, user_agent: str | None, ip: str | None
) -> str:
    settings = get_settings()
    plaintext = random_token(32)
    row = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(plaintext),
        expires_at=utcnow() + timedelta(seconds=settings.refresh_token_ttl_s),
        user_agent=(user_agent or "")[:500] or None,
        ip=ip,
    )
    session.add(row)
    await session.flush()
    return plaintext


async def rotate_refresh_token(
    session: AsyncSession, plaintext: str, *, user_agent: str | None, ip: str | None
) -> RefreshResult:
    row = await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(plaintext))
    )
    if row is None:
        raise AuthenticationError("Invalid session")
    now = utcnow()
    if row.revoked_at is not None:
        # Reuse of a rotated token means it was stolen: kill every session of this user.
        log.warning("refresh.reuse_detected", user_id=row.user_id)
        await session.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == row.user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        raise AuthenticationError("Session invalidated, please sign in again")
    if row.expires_at <= now:
        raise AuthenticationError("Session expired")
    user = await session.get(User, row.user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("Account unavailable")
    new_plaintext = await issue_refresh_token(session, user, user_agent=user_agent, ip=ip)
    new_row = await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(new_plaintext))
    )
    row.revoked_at = now
    row.replaced_by_id = new_row.id if new_row else None
    return RefreshResult(user=user, token=new_plaintext)


async def revoke_refresh_token(session: AsyncSession, plaintext: str) -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == hash_token(plaintext), RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


async def revoke_all_sessions(session: AsyncSession, user_id: str) -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


# --- Invites ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class CreatedInvite:
    invite: Invite
    token: str

    @property
    def link(self) -> str:
        return f"{get_settings().base_url.rstrip('/')}/invite/{self.token}"


async def create_invite(
    session: AsyncSession,
    *,
    org_id: str,
    email: str,
    invited_by: User,
    is_org_admin: bool = False,
    team_id: str | None = None,
    team_role: TeamRole | None = None,
) -> CreatedInvite:
    email = normalize_email(email)
    existing_user = await session.scalar(
        select(User).where(User.org_id == org_id, User.email == email)
    )
    if existing_user:
        raise ConflictError("A user with this email already exists")
    if team_id:
        team = await session.get(Team, team_id)
        if team is None or team.org_id != org_id:
            raise NotFoundError("Team not found")
    # Revoke any outstanding invite for the same address.
    await session.execute(
        update(Invite)
        .where(Invite.org_id == org_id, Invite.email == email, Invite.accepted_at.is_(None))
        .values(revoked_at=utcnow())
    )
    plaintext = random_token(32)
    invite = Invite(
        org_id=org_id,
        email=email,
        token_hash=hash_token(plaintext),
        is_org_admin=is_org_admin,
        team_id=team_id,
        team_role=team_role.value if team_role else None,
        invited_by_id=invited_by.id,
        expires_at=utcnow() + timedelta(seconds=get_settings().invite_ttl_s),
    )
    session.add(invite)
    await session.flush()
    return CreatedInvite(invite=invite, token=plaintext)


async def get_valid_invite(session: AsyncSession, token: str) -> Invite:
    invite = await session.scalar(select(Invite).where(Invite.token_hash == hash_token(token)))
    if invite is None or invite.revoked_at is not None or invite.accepted_at is not None:
        raise NotFoundError("Invite not found or already used")
    if invite.expires_at <= utcnow():
        raise NotFoundError("Invite has expired")
    return invite


async def accept_invite(session: AsyncSession, *, token: str, name: str, password: str) -> User:
    invite = await get_valid_invite(session, token)
    if error := validate_password_strength(password):
        raise ValidationError(error)
    user = User(
        org_id=invite.org_id,
        email=invite.email,
        name=name.strip(),
        password_hash=hash_password(password),
        is_org_admin=invite.is_org_admin,
    )
    session.add(user)
    await session.flush()
    if invite.team_id:
        session.add(
            TeamMembership(
                user_id=user.id,
                team_id=invite.team_id,
                role=TeamRole(invite.team_role or TeamRole.member.value),
            )
        )
    invite.accepted_at = utcnow()
    await session.flush()
    return user
