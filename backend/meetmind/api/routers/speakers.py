from __future__ import annotations

from fastapi import APIRouter, Request

from meetmind.api.request_info import client_ip
from meetmind.api.schemas.meetings import SpeakerMerge, SpeakerOut, SpeakerUpdate
from meetmind.audit.service import record_audit
from meetmind.auth.deps import CurrentUser, SessionDep
from meetmind.core.errors import ValidationError
from meetmind.db.models import SpeakerSource, User
from meetmind.meetings import speakers as svc
from meetmind.meetings.access import get_meeting_for_edit, get_meeting_for_view
from meetmind.speakers.feedback import apply_assignment_feedback

router = APIRouter(prefix="/meetings/{meeting_id}/speakers", tags=["speakers"])


async def speakers_out(session: SessionDep, meeting_id: str) -> list[SpeakerOut]:
    resolved = await svc.load_speakers(session, meeting_id)
    totals = svc.aggregate(resolved)
    total_talk = sum(t["talk_time_s"] for t in totals.values()) or 1.0
    out: list[SpeakerOut] = []
    for r in resolved.rows:
        agg = totals.get(r.id)
        user = resolved.users.get(r.user_id or "")
        out.append(
            SpeakerOut.model_validate(r).model_copy(
                update={
                    "user_name": user.name if user else None,
                    "talk_time_s": round(agg["talk_time_s"], 2) if agg else 0.0,
                    "word_count": int(agg["word_count"]) if agg else 0,
                    "segment_count": int(agg["segment_count"]) if agg else 0,
                    "share": round(agg["talk_time_s"] / total_talk, 4) if agg else 0.0,
                }
            )
        )
    return out


@router.get("", response_model=list[SpeakerOut])
async def list_speakers(
    meeting_id: str, session: SessionDep, user: CurrentUser
) -> list[SpeakerOut]:
    await get_meeting_for_view(session, user, meeting_id)
    return await speakers_out(session, meeting_id)


@router.patch("/{speaker_id}", response_model=list[SpeakerOut])
async def update_speaker(
    meeting_id: str,
    speaker_id: str,
    body: SpeakerUpdate,
    session: SessionDep,
    user: CurrentUser,
    request: Request,
) -> list[SpeakerOut]:
    meeting = await get_meeting_for_edit(session, user, meeting_id)
    speaker = await svc.get_speaker(session, meeting.id, speaker_id)
    previous_user_id, previous_source = speaker.user_id, speaker.source  # Phase 6 feedback
    changes: dict[str, object] = {}
    if body.display_name is not None:
        speaker.display_name = body.display_name.strip()
        speaker.source = SpeakerSource.manual
        changes["display_name"] = speaker.display_name
    if body.clear_user:
        speaker.user_id = None
        changes["user_id"] = None
        if previous_source == SpeakerSource.voiceprint and body.display_name is None:
            # A rejected voiceprint match: back to an anonymous cluster, not the wrong name.
            speaker.display_name = f"Speaker {speaker.order_index + 1}"
            speaker.source = SpeakerSource.diarization
            speaker.confidence = None
    elif body.user_id:
        target = await session.get(User, body.user_id)
        if target is None or target.org_id != meeting.org_id:
            raise ValidationError("Unknown user")
        speaker.user_id = target.id
        speaker.source = SpeakerSource.manual
        speaker.confidence = None
        if body.display_name is None:
            speaker.display_name = target.name
        changes["user_id"] = target.id
    if speaker.user_id != previous_user_id:
        changes.update(
            await apply_assignment_feedback(
                session,
                meeting=meeting,
                speaker=speaker,
                previous_user_id=previous_user_id,
                previous_source=previous_source,
                actor_user_id=user.id,
                ip=client_ip(request),
            )
        )
    record_audit(
        session,
        action="speaker.updated",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={"speaker_id": speaker.id, **changes},
    )
    await session.flush()
    return await speakers_out(session, meeting.id)


@router.post("/{speaker_id}/merge", response_model=list[SpeakerOut])
async def merge_speaker(
    meeting_id: str,
    speaker_id: str,
    body: SpeakerMerge,
    session: SessionDep,
    user: CurrentUser,
    request: Request,
) -> list[SpeakerOut]:
    meeting = await get_meeting_for_edit(session, user, meeting_id)
    target = await svc.merge_speakers(session, meeting.id, speaker_id, body.into_id)
    record_audit(
        session,
        action="speaker.merged",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={"speaker_id": speaker_id, "into_id": target.id},
    )
    return await speakers_out(session, meeting.id)


@router.post("/{speaker_id}/unmerge", response_model=list[SpeakerOut])
async def unmerge_speaker(
    meeting_id: str, speaker_id: str, session: SessionDep, user: CurrentUser, request: Request
) -> list[SpeakerOut]:
    meeting = await get_meeting_for_edit(session, user, meeting_id)
    await svc.unmerge_speaker(session, meeting.id, speaker_id)
    record_audit(
        session,
        action="speaker.unmerged",
        org_id=user.org_id,
        actor_user_id=user.id,
        target_type="meeting",
        target_id=meeting.id,
        ip=client_ip(request),
        meta={"speaker_id": speaker_id},
    )
    return await speakers_out(session, meeting.id)
