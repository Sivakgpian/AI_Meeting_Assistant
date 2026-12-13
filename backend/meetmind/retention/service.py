"""Retention: delete meetings older than the organization's `retention_days`, purge dead share
links and API keys, and expire speaker profiles (Phase 6 contract).

A meeting is deleted the same way as from the UI: every storage object under its prefix, then
the database row (all transcript, speaker, intelligence, job and share rows cascade), with one
audit entry per meeting. Each meeting is committed on its own so a failure part-way keeps the
work already done and the run can simply be repeated.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from meetmind.audit.service import record_audit
from meetmind.core.logging import get_logger
from meetmind.db.base import utcnow
from meetmind.db.models import (
    ApiKey,
    Job,
    JobStatus,
    Meeting,
    MeetingStatus,
    Organization,
    ShareLink,
)
from meetmind.storage import get_storage
from meetmind.storage.factory import meeting_prefix

log = get_logger(__name__)

API_KEY_PURGE_AFTER = timedelta(days=90)
# Meetings in these states are left alone: a bot is about to record, or is recording.
_LIVE_STATUSES = (MeetingStatus.scheduled.value, MeetingStatus.capturing.value)


@dataclass
class RetentionReport:
    meetings_deleted: int = 0
    objects_deleted: int = 0
    share_links_purged: int = 0
    api_keys_purged: int = 0
    speaker_profiles_purged: int | None = None
    errors: list[str] = field(default_factory=list)


def org_retention_days(org: Organization) -> int | None:
    value = (org.settings or {}).get("retention_days")
    if value in (None, "", 0):
        return None
    try:
        days = int(value)
    except (TypeError, ValueError):
        return None
    return days if days > 0 else None


def expired_meetings_query(org_id: str, cutoff: datetime):  # type: ignore[no-untyped-def]
    """Meetings recorded and created before the cutoff, not live, without an active job."""
    active_job = (
        select(Job.id)
        .where(Job.meeting_id == Meeting.id, Job.status.in_([JobStatus.queued, JobStatus.running]))
        .exists()
    )
    return select(Meeting).where(
        Meeting.org_id == org_id,
        Meeting.starts_at < cutoff,
        Meeting.created_at < cutoff,
        Meeting.status.not_in(_LIVE_STATUSES),
        ~active_job,
    )


async def count_expired(session: AsyncSession, org: Organization, now: datetime) -> int:
    days = org_retention_days(org)
    if days is None:
        return 0
    query = expired_meetings_query(org.id, now - timedelta(days=days))
    return int(await session.scalar(select(func.count()).select_from(query.subquery())) or 0)


async def delete_meeting_securely(
    session: AsyncSession, meeting: Meeting, *, reason: str, actor_user_id: str | None = None
) -> int:
    """Storage first (so no orphaned audio survives a DB failure), then the cascading row."""
    storage = get_storage()
    objects = await asyncio.to_thread(
        storage.delete_prefix, meeting_prefix(meeting.org_id, meeting.id)
    )
    record_audit(
        session,
        action="meeting.retention_deleted" if reason == "retention" else "meeting.deleted",
        org_id=meeting.org_id,
        actor_user_id=actor_user_id,
        target_type="meeting",
        target_id=meeting.id,
        meta={
            "title": meeting.title,
            "starts_at": meeting.starts_at.isoformat(),
            "objects_deleted": objects,
            "reason": reason,
        },
    )
    await session.delete(meeting)
    return int(objects or 0)


async def run_retention(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    now: datetime | None = None,
    org_id: str | None = None,
) -> RetentionReport:
    """Apply retention. `org_id` limits the run to one organization (the admin "Run now"
    button): its meetings, share links and API keys only. Expired voice profiles are purged
    only by the instance-wide run (worker / CLI), because the Phase 6 contract is global."""
    now = now or utcnow()
    report = RetentionReport()
    async with session_factory() as session:
        org_query = select(Organization)
        if org_id is not None:
            org_query = org_query.where(Organization.id == org_id)
        orgs = list((await session.scalars(org_query)).all())

    for org in orgs:
        days = org_retention_days(org)
        if days is None:
            continue
        cutoff = now - timedelta(days=days)
        async with session_factory() as session:
            ids = list(
                (
                    await session.scalars(
                        expired_meetings_query(org.id, cutoff).with_only_columns(Meeting.id)
                    )
                ).all()
            )
        for meeting_id in ids:
            async with session_factory() as session:
                try:
                    meeting = await session.get(Meeting, meeting_id)
                    if meeting is None:
                        continue
                    report.objects_deleted += await delete_meeting_securely(
                        session, meeting, reason="retention"
                    )
                    await session.commit()
                    report.meetings_deleted += 1
                except Exception as exc:  # noqa: BLE001 (one bad meeting must not stop the run)
                    await session.rollback()
                    report.errors.append(f"meeting {meeting_id}: {exc}")
                    log.error("retention.meeting_failed", meeting_id=meeting_id, error=str(exc))
        if ids:
            log.info("retention.org_done", org_id=org.id, retention_days=days, meetings=len(ids))

    async with session_factory() as session:
        share_filter = or_(ShareLink.expires_at < now, ShareLink.revoked_at.is_not(None))
        if org_id is not None:
            share_filter = and_(ShareLink.org_id == org_id, share_filter)
        shares = await session.execute(delete(ShareLink).where(share_filter))
        report.share_links_purged = int(getattr(shares, "rowcount", 0) or 0)
        key_cutoff = now - API_KEY_PURGE_AFTER
        key_filter = or_(
            and_(ApiKey.revoked_at.is_not(None), ApiKey.revoked_at < key_cutoff),
            and_(ApiKey.expires_at.is_not(None), ApiKey.expires_at < key_cutoff),
        )
        if org_id is not None:
            key_filter = and_(ApiKey.org_id == org_id, key_filter)
        keys = await session.execute(delete(ApiKey).where(key_filter))
        report.api_keys_purged = int(getattr(keys, "rowcount", 0) or 0)
        await session.commit()

    if org_id is None:
        report.speaker_profiles_purged = await _purge_speaker_profiles(session_factory, now, report)
    log.info(
        "retention.done",
        meetings=report.meetings_deleted,
        objects=report.objects_deleted,
        share_links=report.share_links_purged,
        api_keys=report.api_keys_purged,
        speaker_profiles=report.speaker_profiles_purged,
        errors=len(report.errors),
    )
    return report


async def _purge_speaker_profiles(
    session_factory: async_sessionmaker[AsyncSession], now: datetime, report: RetentionReport
) -> int | None:
    """Phase 6 contract: meetmind.speakers.profiles.purge_expired(session, now) -> int."""
    try:
        from meetmind.speakers.profiles import purge_expired  # type: ignore[import-not-found]
    except ImportError:
        log.info("retention.speaker_profiles_unavailable")
        return None
    async with session_factory() as session:
        try:
            count = int(await purge_expired(session, now))
            await session.commit()
            return count
        except Exception as exc:  # noqa: BLE001
            await session.rollback()
            report.errors.append(f"speaker profiles: {exc}")
            log.error("retention.speaker_profiles_failed", error=str(exc))
            return None
