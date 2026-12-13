"""Learning from users' speaker assignments.

- Assigning a meeting speaker to a person with an active profile adds that cluster's centroid
  to the profile as a `confirmed` sample (if MM_SPEAKER_LEARN_FROM_CONFIRMATIONS is on, the
  centroid is plausibly the same voice, and the pair was never rejected).
- Taking a voiceprint match away (unassign or assign someone else) marks that profile as
  rejected for the cluster: the identify stage never proposes it again for this cluster and its
  centroid is never learned into that profile; a sample learned from it earlier is removed.
"""

from __future__ import annotations

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind.core.logging import get_logger
from meetmind.core.settings import get_settings
from meetmind.db.models import (
    Meeting,
    MeetingSpeaker,
    MeetingSpeakerEmbedding,
    SpeakerProfile,
    SpeakerProfileStatus,
    SpeakerSource,
)
from meetmind.speakers import profiles as profile_svc
from meetmind.speakers.embedding import EMBEDDING_MODEL_ID

log = get_logger(__name__)


async def _centroid_row(
    session: AsyncSession, meeting_id: str, speaker_key: str
) -> MeetingSpeakerEmbedding | None:
    return await session.scalar(
        select(MeetingSpeakerEmbedding).where(
            MeetingSpeakerEmbedding.meeting_id == meeting_id,
            MeetingSpeakerEmbedding.speaker_key == speaker_key,
        )
    )


async def _profile_for(session: AsyncSession, org_id: str, user_id: str) -> SpeakerProfile | None:
    return await session.scalar(
        select(SpeakerProfile).where(
            SpeakerProfile.org_id == org_id, SpeakerProfile.user_id == user_id
        )
    )


async def apply_assignment_feedback(
    session: AsyncSession,
    *,
    meeting: Meeting,
    speaker: MeetingSpeaker,
    previous_user_id: str | None,
    previous_source: str,
    actor_user_id: str,
    ip: str | None = None,
) -> dict[str, object]:
    """Call after a PATCH changed `speaker.user_id`. Returns what happened (for the audit)."""
    outcome: dict[str, object] = {}
    if previous_user_id == speaker.user_id:
        return outcome
    row = await _centroid_row(session, meeting.id, speaker.key)

    previous = (
        await _profile_for(session, meeting.org_id, previous_user_id) if previous_user_id else None
    )
    if previous is not None:
        # Whoever this cluster was attributed to before is not it: drop what it taught them.
        removed = await profile_svc.remove_confirmed_samples(
            session, previous.id, meeting_id=meeting.id, speaker_key=speaker.key
        )
        if removed:
            outcome["unlearned_samples"] = removed
        if previous_source == SpeakerSource.voiceprint and row is not None:
            # A voiceprint match a user took away: never propose or learn this pair again.
            if previous.id not in (row.rejected_profile_ids or []):
                row.rejected_profile_ids = [*(row.rejected_profile_ids or []), previous.id]
            if row.match_profile_id == previous.id:
                row.match_profile_id = None
                row.match_score = None
            outcome["rejected_profile_id"] = previous.id

    settings = get_settings()
    if not (speaker.user_id and settings.speaker_learn_from_confirmations and row is not None):
        return outcome
    profile = await _profile_for(session, meeting.org_id, speaker.user_id)
    if profile is None or profile.status != SpeakerProfileStatus.active:
        return outcome
    if profile.id in (row.rejected_profile_ids or []) or row.embedding_model != EMBEDDING_MODEL_ID:
        return outcome
    vector = np.asarray(row.embedding, dtype=np.float32)
    reference = await profile_svc.profile_centroid(session, profile.id)
    if reference is None:
        # The person has not recorded a sample yet. Their voiceprint must start from their own
        # enrollment: another user's assignment never creates one (nobody enrolls someone else).
        outcome["learn_skipped"] = "no_enrollment"
        return outcome
    score = float(np.dot(vector, reference))
    if score < settings.speaker_learn_min_score:
        # Assigning a clearly different voice is a naming decision, not a voice sample.
        outcome["learn_skipped_score"] = round(score, 4)
        return outcome
    sample = await profile_svc.add_confirmed_sample(
        session,
        profile,
        vector,
        meeting_id=meeting.id,
        speaker_key=speaker.key,
        duration_s=row.duration_s,
        actor_user_id=actor_user_id,
        ip=ip,
        model=row.embedding_model,
    )
    if sample is not None:
        outcome["learned_profile_id"] = profile.id
    return outcome
