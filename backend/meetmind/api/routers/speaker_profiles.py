"""Voice profiles (Phase 6): the person's own consent, enrollment and deletion; admin listing and
deletion. Nobody can create or enroll a profile for someone else: every write endpoint for
profile content acts on the authenticated user only."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path, PurePosixPath
from typing import Annotated

from fastapi import APIRouter, File, Request, Response, UploadFile
from sqlalchemy import select

from meetmind.api.request_info import client_ip
from meetmind.api.schemas.speaker_profiles import (
    AdminSpeakerProfileOut,
    ConsentIn,
    ConsentText,
    EnrollResult,
    MySpeakerProfile,
    SpeakerProfileOut,
)
from meetmind.auth.deps import CurrentUser, OrgAdmin, SessionDep
from meetmind.auth.rate_limit import RateLimited
from meetmind.core.errors import NotFoundError, ValidationError
from meetmind.core.settings import get_settings
from meetmind.db.models import SpeakerProfile, SpeakerSampleSource, User
from meetmind.speakers import enrollment
from meetmind.speakers import profiles as svc
from meetmind.speakers.consent import CONSENT_VERSION, consent_payload

router = APIRouter(prefix="/speaker-profiles", tags=["speaker-profiles"])

CHUNK = 1024 * 1024


def _profile_out(profile: SpeakerProfile, counts: dict[str, int]) -> SpeakerProfileOut:
    return SpeakerProfileOut(
        id=profile.id,
        status=profile.status,
        consent_given_at=profile.consent_given_at,
        consent_version=profile.consent_version,
        consent_current=profile.consent_version == CONSENT_VERSION,
        retention_until=profile.retention_until,
        sample_count=profile.sample_count,
        enrollment_samples=counts.get(SpeakerSampleSource.enrollment.value, 0),
        confirmed_samples=counts.get(SpeakerSampleSource.confirmed.value, 0),
        embedding_model=profile.embedding_model,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )


async def _out(session: SessionDep, profile: SpeakerProfile) -> SpeakerProfileOut:
    counts = await svc.sample_counts(session, [profile.id])
    return _profile_out(profile, counts.get(profile.id, {}))


@router.get("/me", response_model=MySpeakerProfile)
async def my_profile(session: SessionDep, user: CurrentUser) -> MySpeakerProfile:
    settings = get_settings()
    profile = await svc.get_profile_for_user(session, user)
    return MySpeakerProfile(
        profile=await _out(session, profile) if profile else None,
        consent=ConsentText(**consent_payload()),
        retention_days=settings.speaker_profile_retention_days,
        min_sample_s=enrollment.MIN_SAMPLE_S,
        max_sample_s=enrollment.MAX_SAMPLE_S,
        learn_from_confirmations=settings.speaker_learn_from_confirmations,
        identification_enabled=settings.speaker_identification_enabled,
    )


@router.post("/me/consent", response_model=SpeakerProfileOut)
async def give_consent(
    body: ConsentIn, session: SessionDep, user: CurrentUser, request: Request
) -> SpeakerProfileOut:
    profile = await svc.give_consent(
        session, user, consent_version=body.consent_text_version, ip=client_ip(request)
    )
    return await _out(session, profile)


@router.post(
    "/me/enroll",
    response_model=EnrollResult,
    dependencies=[RateLimited("speaker_enroll", limit=12, window_s=3600)],
)
async def enroll(
    session: SessionDep,
    user: CurrentUser,
    request: Request,
    file: Annotated[UploadFile, File()],
) -> EnrollResult:
    profile = svc.require_consented(await svc.get_profile_for_user(session, user))
    suffix = PurePosixPath(file.filename or "sample.webm").suffix.lower() or ".webm"
    if suffix not in enrollment.ALLOWED_SUFFIXES:
        raise ValidationError(f"Unsupported audio type '{suffix}'")
    tmp = Path(tempfile.mkdtemp(prefix="upload-", dir=enrollment.work_root()))
    try:
        src = tmp / f"sample{suffix}"
        total = 0
        with src.open("wb") as fh:  # noqa: ASYNC230 (small bounded writes of an upload)
            while chunk := await file.read(CHUNK):
                total += len(chunk)
                if total > enrollment.MAX_UPLOAD_BYTES:
                    raise ValidationError("The sample is too large (50 MB maximum)")
                fh.write(chunk)
        if total == 0:
            raise ValidationError("The uploaded sample is empty")
        # End the read transaction first: the embedding can take minutes on a busy CPU and must
        # not hold a pooled connection idle in a transaction meanwhile.
        await session.commit()
        result = await enrollment.compute_enrollment_embedding(src)
    finally:
        # The raw sample is never kept, whatever happened above.
        shutil.rmtree(tmp, ignore_errors=True)
    # The person may have deleted the profile (or withdrawn consent) while it was computed.
    profile = svc.require_consented(await svc.get_profile_for_user(session, user))
    await svc.add_enrollment_sample(
        session,
        profile,
        result.vector,
        duration_s=result.speech_s,
        actor_user_id=user.id,
        ip=client_ip(request),
        model=result.model,
    )
    return EnrollResult(
        profile=await _out(session, profile),
        speech_s=result.speech_s,
        duration_s=result.duration_s,
    )


@router.delete("/me", status_code=204)
async def delete_my_profile(session: SessionDep, user: CurrentUser, request: Request) -> Response:
    profile = await svc.get_profile_for_user(session, user)
    if profile is None:
        raise NotFoundError("You have no voice profile")
    await svc.delete_profile(
        session, profile, actor_user_id=user.id, reason="owner_request", ip=client_ip(request)
    )
    return Response(status_code=204)


@router.get("", response_model=list[AdminSpeakerProfileOut])
async def list_profiles(session: SessionDep, admin: OrgAdmin) -> list[AdminSpeakerProfileOut]:
    rows = (
        await session.execute(
            select(SpeakerProfile, User)
            .join(User, User.id == SpeakerProfile.user_id)
            .where(SpeakerProfile.org_id == admin.org_id)
            .order_by(User.name, User.email)
        )
    ).all()
    counts = await svc.sample_counts(session, [p.id for p, _ in rows])
    return [
        AdminSpeakerProfileOut(
            **_profile_out(p, counts.get(p.id, {})).model_dump(),
            user_id=u.id,
            user_name=u.name,
            user_email=u.email,
            user_active=u.is_active,
        )
        for p, u in rows
    ]


@router.delete("/{profile_id}", status_code=204)
async def delete_profile(
    profile_id: str, session: SessionDep, admin: OrgAdmin, request: Request
) -> Response:
    profile = await session.get(SpeakerProfile, profile_id)
    if profile is None or profile.org_id != admin.org_id:
        raise NotFoundError("Voice profile not found")
    await svc.delete_profile(
        session, profile, actor_user_id=admin.id, reason="admin_request", ip=client_ip(request)
    )
    return Response(status_code=204)
