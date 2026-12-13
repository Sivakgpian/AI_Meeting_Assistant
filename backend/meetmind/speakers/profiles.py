"""Voice profile lifecycle: consent, enrollment samples, confirmed samples, deletion, retention.

Every function adds to the caller's session; the caller commits (request or job transaction)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.audit.service import record_audit
from meetmind.core.errors import ConflictError, ValidationError
from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings
from meetmind.db.base import utcnow
from meetmind.db.models import (
    MeetingSpeakerEmbedding,
    SpeakerEmbedding,
    SpeakerProfile,
    SpeakerProfileStatus,
    SpeakerSampleSource,
    TeamMembership,
    User,
)
from meetmind.speakers.consent import CONSENT_TEXT, CONSENT_VERSION
from meetmind.speakers.embedding import EMBEDDING_MODEL_ID, centroid

log = get_logger(__name__)


@dataclass(slots=True)
class ActiveProfile:
    profile: SpeakerProfile
    user: User
    centroid: np.ndarray  # L2-normalised mean of the profile's samples


def retention_from(now: datetime) -> datetime:
    return now + timedelta(days=get_settings().speaker_profile_retention_days)


async def get_profile_for_user(session: AsyncSession, user: User) -> SpeakerProfile | None:
    # populate_existing: sessions do not expire on commit, so a re-read after a long operation
    # (enrollment) must refresh an already-loaded profile instead of returning stale attributes.
    return await session.scalar(
        select(SpeakerProfile)
        .where(SpeakerProfile.org_id == user.org_id, SpeakerProfile.user_id == user.id)
        .execution_options(populate_existing=True)
    )


async def give_consent(
    session: AsyncSession,
    user: User,
    *,
    consent_version: str,
    ip: str | None = None,
    now: datetime | None = None,
) -> SpeakerProfile:
    """Record the person's own consent (creates the profile, or renews it). Only the person can
    call this for themselves: the API passes the authenticated user, never a target id."""
    if consent_version != CONSENT_VERSION:
        raise ValidationError(
            "The consent text changed; reload the page and read the current version",
            details={"current_version": CONSENT_VERSION},
        )
    now = now or utcnow()
    profile = await get_profile_for_user(session, user)
    if profile is None:
        profile = SpeakerProfile(
            org_id=user.org_id, user_id=user.id, display_name=user.name, sample_count=0
        )
        session.add(profile)
    profile.status = SpeakerProfileStatus.active
    profile.display_name = user.name
    profile.consent_given_at = now
    profile.consent_text = CONSENT_TEXT
    profile.consent_version = CONSENT_VERSION
    profile.retention_until = retention_from(now)
    await session.flush()
    record_audit(
        session,
        action="speaker_profile.consent_given",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="speaker_profile",
        target_id=profile.id,
        ip=ip,
        meta={"consent_version": CONSENT_VERSION},
    )
    return profile


def require_consented(profile: SpeakerProfile | None) -> SpeakerProfile:
    if profile is None or profile.consent_given_at is None:
        raise ConflictError("Give consent before recording a voice sample")
    if profile.status != SpeakerProfileStatus.active:
        raise ConflictError("This voice profile is revoked; give consent again to re-enable it")
    if profile.consent_version != CONSENT_VERSION:
        raise ConflictError("The consent text changed; please review and accept it again")
    return profile


async def recount(session: AsyncSession, profile: SpeakerProfile) -> int:
    count = await session.scalar(
        select(func.count())
        .select_from(SpeakerEmbedding)
        .where(SpeakerEmbedding.profile_id == profile.id)
    )
    profile.sample_count = int(count or 0)
    return profile.sample_count


async def _prune(
    session: AsyncSession, profile: SpeakerProfile, source: SpeakerSampleSource, keep: int
) -> None:
    """Keep only the newest `keep` samples of one source."""
    ids = (
        await session.scalars(
            select(SpeakerEmbedding.id)
            .where(SpeakerEmbedding.profile_id == profile.id, SpeakerEmbedding.source == source)
            .order_by(SpeakerEmbedding.created_at.desc(), SpeakerEmbedding.id.desc())
            .offset(max(0, keep))
        )
    ).all()
    if ids:
        await session.execute(delete(SpeakerEmbedding).where(SpeakerEmbedding.id.in_(ids)))


async def add_enrollment_sample(
    session: AsyncSession,
    profile: SpeakerProfile,
    vector: np.ndarray,
    *,
    duration_s: float,
    actor_user_id: str,
    ip: str | None = None,
    model: str = EMBEDDING_MODEL_ID,
    now: datetime | None = None,
) -> SpeakerEmbedding:
    """Store one enrollment voiceprint (raw audio is never passed in, only the embedding).
    The person's own action renews the retention period."""
    require_consented(profile)
    if model != profile.embedding_model and profile.embedding_model is not None:
        # A model change makes old vectors incomparable: start the profile afresh.
        await session.execute(
            delete(SpeakerEmbedding).where(SpeakerEmbedding.profile_id == profile.id)
        )
    now = now or utcnow()
    sample = SpeakerEmbedding(
        profile_id=profile.id,
        org_id=profile.org_id,
        embedding=_as_list(vector),
        source=SpeakerSampleSource.enrollment,
        duration_s=round(float(duration_s), 2),
        embedding_model=model,
        created_at=now,
    )
    session.add(sample)
    await session.flush()
    await _prune(
        session,
        profile,
        SpeakerSampleSource.enrollment,
        get_settings().speaker_max_enrollment_samples,
    )
    profile.embedding_model = model
    profile.retention_until = retention_from(now)
    await recount(session, profile)
    record_audit(
        session,
        action="speaker_profile.enrolled",
        org_id=profile.org_id,
        actor_user_id=actor_user_id,
        target_type="speaker_profile",
        target_id=profile.id,
        ip=ip,
        meta={"duration_s": sample.duration_s, "samples": profile.sample_count},
    )
    await session.flush()
    return sample


async def add_confirmed_sample(
    session: AsyncSession,
    profile: SpeakerProfile,
    vector: np.ndarray,
    *,
    meeting_id: str,
    speaker_key: str,
    duration_s: float,
    actor_user_id: str | None,
    ip: str | None = None,
    model: str = EMBEDDING_MODEL_ID,
) -> SpeakerEmbedding | None:
    """Add a meeting cluster a user confirmed as this person. Idempotent per (meeting, key);
    bounded by MM_SPEAKER_MAX_CONFIRMED_SAMPLES (oldest dropped first). Only under the person's
    current, unexpired consent: an outdated consent text or a lapsed retention date stops all
    learning until the person acts again."""
    if profile.status != SpeakerProfileStatus.active or profile.consent_given_at is None:
        return None
    if profile.consent_version != CONSENT_VERSION:
        return None
    if profile.retention_until is not None and profile.retention_until <= utcnow():
        return None
    if profile.embedding_model and profile.embedding_model != model:
        return None
    exists = await session.scalar(
        select(SpeakerEmbedding.id).where(
            SpeakerEmbedding.profile_id == profile.id,
            SpeakerEmbedding.meeting_id == meeting_id,
            SpeakerEmbedding.speaker_key == speaker_key,
        )
    )
    if exists:
        return None
    sample = SpeakerEmbedding(
        profile_id=profile.id,
        org_id=profile.org_id,
        embedding=_as_list(vector),
        source=SpeakerSampleSource.confirmed,
        meeting_id=meeting_id,
        speaker_key=speaker_key,
        duration_s=round(float(duration_s), 2),
        embedding_model=model,
    )
    session.add(sample)
    await session.flush()
    await _prune(
        session,
        profile,
        SpeakerSampleSource.confirmed,
        get_settings().speaker_max_confirmed_samples,
    )
    profile.embedding_model = profile.embedding_model or model
    await recount(session, profile)
    record_audit(
        session,
        action="speaker_profile.sample_learned",
        org_id=profile.org_id,
        actor_user_id=actor_user_id,
        target_type="speaker_profile",
        target_id=profile.id,
        ip=ip,
        meta={"meeting_id": meeting_id, "speaker_key": speaker_key},
    )
    await session.flush()
    return sample


async def remove_confirmed_samples(
    session: AsyncSession, profile_id: str, *, meeting_id: str, speaker_key: str
) -> int:
    result = await session.execute(
        delete(SpeakerEmbedding).where(
            SpeakerEmbedding.profile_id == profile_id,
            SpeakerEmbedding.meeting_id == meeting_id,
            SpeakerEmbedding.speaker_key == speaker_key,
            SpeakerEmbedding.source == SpeakerSampleSource.confirmed,
        )
    )
    removed = int(getattr(result, "rowcount", 0) or 0)
    if removed:
        profile = await session.get(SpeakerProfile, profile_id)
        if profile is not None:
            await recount(session, profile)
    return removed


async def delete_profile(
    session: AsyncSession,
    profile: SpeakerProfile,
    *,
    actor_user_id: str | None,
    reason: str,
    ip: str | None = None,
) -> int:
    """Delete the profile and every voiceprint it holds (explicitly, not only by cascade, so
    the count is audited). Meeting speakers already named stay named: a name is not biometric."""
    result = await session.execute(
        delete(SpeakerEmbedding).where(SpeakerEmbedding.profile_id == profile.id)
    )
    removed = int(getattr(result, "rowcount", 0) or 0)
    await session.execute(
        update(MeetingSpeakerEmbedding)
        .where(MeetingSpeakerEmbedding.match_profile_id == profile.id)
        .values(match_profile_id=None)
    )
    record_audit(
        session,
        action="speaker_profile.deleted",
        org_id=profile.org_id,
        actor_user_id=actor_user_id,
        target_type="speaker_profile",
        target_id=profile.id,
        ip=ip,
        meta={"user_id": profile.user_id, "reason": reason, "embeddings_deleted": removed},
    )
    await session.delete(profile)
    await session.flush()
    return removed


async def purge_expired(session: AsyncSession, now: datetime) -> int:
    """Delete every profile whose retention period ended (with all its embeddings), audit each
    deletion, and drop meeting cluster centroids that were never matched or confirmed and are
    older than MM_SPEAKER_CENTROID_RETENTION_DAYS. Returns the number of profiles deleted."""
    expired = (
        await session.scalars(
            select(SpeakerProfile).where(
                SpeakerProfile.retention_until.is_not(None), SpeakerProfile.retention_until < now
            )
        )
    ).all()
    for profile in expired:
        await delete_profile(session, profile, actor_user_id=None, reason="retention_expired")
    cutoff = now - timedelta(days=get_settings().speaker_centroid_retention_days)
    stale = await session.execute(
        delete(MeetingSpeakerEmbedding).where(
            MeetingSpeakerEmbedding.created_at < cutoff,
            MeetingSpeakerEmbedding.match_profile_id.is_(None),
        )
    )
    stale_count = int(getattr(stale, "rowcount", 0) or 0)
    if expired or stale_count:
        log.info("speaker_profiles.purged", profiles=len(expired), centroids=stale_count)
    await session.flush()
    return len(expired)


async def load_active_profiles(
    session: AsyncSession, org_id: str, *, now: datetime | None = None
) -> list[ActiveProfile]:
    """Profiles usable for matching: active, consented to the current text, within retention,
    owned by an active user, with at least one sample of the current embedding model."""
    now = now or utcnow()
    rows = (
        await session.execute(
            select(SpeakerProfile, User)
            .join(User, User.id == SpeakerProfile.user_id)
            .where(
                SpeakerProfile.org_id == org_id,
                SpeakerProfile.status == SpeakerProfileStatus.active,
                SpeakerProfile.consent_given_at.is_not(None),
                SpeakerProfile.consent_version == CONSENT_VERSION,
                SpeakerProfile.retention_until > now,
                SpeakerProfile.sample_count > 0,
                User.is_active.is_(True),
            )
            .order_by(SpeakerProfile.created_at)
        )
    ).all()
    if not rows:
        return []
    profile_ids = [p.id for p, _ in rows]
    samples = (
        await session.execute(
            select(SpeakerEmbedding.profile_id, SpeakerEmbedding.embedding).where(
                SpeakerEmbedding.profile_id.in_(profile_ids),
                SpeakerEmbedding.embedding_model == EMBEDDING_MODEL_ID,
            )
        )
    ).all()
    by_profile: dict[str, list[np.ndarray]] = {}
    for profile_id, emb in samples:
        by_profile.setdefault(profile_id, []).append(np.asarray(emb, dtype=np.float32))
    out: list[ActiveProfile] = []
    for profile, user in rows:
        vectors = by_profile.get(profile.id)
        if vectors:
            out.append(ActiveProfile(profile, user, centroid(np.stack(vectors))))
    return out


async def team_member_user_ids(session: AsyncSession, team_id: str) -> set[str]:
    """Every user id currently a member of the team (for team-scoped voice matching)."""
    rows = await session.scalars(
        select(TeamMembership.user_id).where(TeamMembership.team_id == team_id)
    )
    return set(rows.all())


async def profile_centroid(session: AsyncSession, profile_id: str) -> np.ndarray | None:
    vectors = (
        await session.scalars(
            select(SpeakerEmbedding.embedding).where(
                SpeakerEmbedding.profile_id == profile_id,
                SpeakerEmbedding.embedding_model == EMBEDDING_MODEL_ID,
            )
        )
    ).all()
    if not vectors:
        return None
    return centroid(np.stack([np.asarray(v, dtype=np.float32) for v in vectors]))


async def sample_counts(session: AsyncSession, profile_ids: list[str]) -> dict[str, dict[str, int]]:
    """{profile_id: {source: count}} without loading vectors."""
    if not profile_ids:
        return {}
    rows = (
        await session.execute(
            select(SpeakerEmbedding.profile_id, SpeakerEmbedding.source, func.count())
            .where(SpeakerEmbedding.profile_id.in_(profile_ids))
            .group_by(SpeakerEmbedding.profile_id, SpeakerEmbedding.source)
        )
    ).all()
    out: dict[str, dict[str, int]] = {}
    for profile_id, source, count in rows:
        out.setdefault(profile_id, {})[str(source)] = int(count)
    return out


def _as_list(vector: np.ndarray) -> list[float]:
    arr = np.asarray(vector, dtype=np.float32).reshape(-1)
    return [float(x) for x in arr]
