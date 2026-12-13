"""Phase 6 end to end without the embedding model: consent, enrollment endpoint (real ffmpeg
decode; the embedding child process is replaced by a synthetic vector), deletion, admin listing,
identification with synthetic centroids, feedback learning/rejection, retention purge."""

from __future__ import annotations

import io
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
import soundfile as sf
from sqlalchemy import func, select

from meetmind.core.settings import get_settings
from meetmind.db.base import utcnow
from meetmind.db.models import (
    AuditLog,
    Job,
    JobStatus,
    Meeting,
    MeetingSpeaker,
    MeetingSpeakerEmbedding,
    MeetingStatus,
    Recording,
    RecordingKind,
    SpeakerEmbedding,
    SpeakerProfile,
    SpeakerSource,
    User,
)
from meetmind.db.session import get_session_factory
from meetmind.pipeline.context import StageContext
from meetmind.pipeline.stage import StageSkipped
from meetmind.pipeline.stages.identify_speakers import IdentifySpeakersStage, apply_identification
from meetmind.speakers import profiles as profile_svc
from meetmind.speakers.consent import CONSENT_VERSION
from meetmind.speakers.embedding import EMBEDDING_DIM, EMBEDDING_MODEL_ID
from meetmind.speakers.enrollment import EnrollmentEmbedding
from meetmind.storage import get_storage

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("truncate_db")]

ADMIN = {
    "org_name": "FlowIQ",
    "email": "admin@example.com",
    "name": "Admin",
    "password": "AdminPassw0rd!",
}


def basis(i: int) -> np.ndarray:
    v = np.zeros(EMBEDDING_DIM, dtype=np.float32)
    v[i] = 1.0
    return v


def mix(a: np.ndarray, b: np.ndarray, cos_a: float) -> np.ndarray:
    """Unit vector with cosine `cos_a` to a (a, b orthonormal)."""
    v = cos_a * a + float(np.sqrt(1 - cos_a**2)) * b
    return (v / np.linalg.norm(v)).astype(np.float32)


def wav_bytes(seconds: float) -> bytes:
    t = np.arange(int(16000 * seconds)) / 16000.0
    buf = io.BytesIO()
    sf.write(buf, (0.1 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), 16000, format="WAV")
    return buf.getvalue()


async def _setup(client: httpx.AsyncClient) -> dict[str, Any]:
    res = await client.post("/api/v1/auth/setup", json=ADMIN)
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['access_token']}"
    return res.json()["user"]


async def _invite(client: httpx.AsyncClient, email: str, name: str) -> tuple[str, dict[str, str]]:
    invite = await client.post("/api/v1/invites", json={"email": email})
    assert invite.status_code == 201, invite.text
    token = invite.json()["link"].rsplit("/", 1)[-1]
    admin_auth = client.headers.pop("Authorization")
    accepted = await client.post(
        f"/api/v1/auth/invites/{token}/accept", json={"name": name, "password": "BobPassw0rd!!"}
    )
    client.headers["Authorization"] = admin_auth
    assert accepted.status_code == 200, accepted.text
    return accepted.json()["user"]["id"], {
        "Authorization": f"Bearer {accepted.json()['access_token']}"
    }


async def _count(model: Any, *where: Any) -> int:
    async with get_session_factory()() as session:
        return int(await session.scalar(select(func.count()).select_from(model).where(*where)) or 0)


async def _audit_actions() -> list[str]:
    async with get_session_factory()() as session:
        return list((await session.scalars(select(AuditLog.action))).all())


async def _store_sample(user_id: str, vector: np.ndarray) -> str:
    async with get_session_factory()() as session:
        user = await session.get(User, user_id)
        assert user is not None
        profile = await profile_svc.get_profile_for_user(session, user)
        assert profile is not None
        await profile_svc.add_enrollment_sample(
            session, profile, vector, duration_s=20.0, actor_user_id=user_id
        )
        await session.commit()
        return profile.id


async def test_consent_enroll_delete_and_admin_listing(
    client: httpx.AsyncClient, monkeypatch: Any
) -> None:
    admin = await _setup(client)
    bob_id, bob = await _invite(client, "bob@example.com", "Bob")

    me = (await client.get("/api/v1/speaker-profiles/me", headers=bob)).json()
    assert me["profile"] is None and me["consent"]["version"] == CONSENT_VERSION
    assert "voice profile" in me["consent"]["text"] and me["min_sample_s"] == 10

    # No consent, no enrollment (checked before any audio is read).
    files = {"file": ("sample.wav", wav_bytes(12), "audio/wav")}
    no_consent = await client.post("/api/v1/speaker-profiles/me/enroll", files=files, headers=bob)
    assert no_consent.status_code == 409, no_consent.text

    stale = await client.post(
        "/api/v1/speaker-profiles/me/consent", json={"consent_text_version": "old"}, headers=bob
    )
    assert stale.status_code == 422
    consent = await client.post(
        "/api/v1/speaker-profiles/me/consent",
        json={"consent_text_version": CONSENT_VERSION},
        headers=bob,
    )
    assert consent.status_code == 200, consent.text
    profile = consent.json()
    assert profile["sample_count"] == 0 and profile["consent_current"] is True
    assert profile["retention_until"]

    # Real decode path: a 3 s clip is refused before any embedding is computed.
    short = await client.post(
        "/api/v1/speaker-profiles/me/enroll",
        files={"file": ("short.wav", wav_bytes(3), "audio/wav")},
        headers=bob,
    )
    assert short.status_code == 422 and "at least 10" in short.json()["error"]["message"]
    # A too-long upload is cut while decoding (bounded disk/CPU) and then refused.
    long = await client.post(
        "/api/v1/speaker-profiles/me/enroll",
        files={"file": ("long.wav", wav_bytes(130), "audio/wav")},
        headers=bob,
    )
    assert long.status_code == 422 and "under 120" in long.json()["error"]["message"]
    garbage = await client.post(
        "/api/v1/speaker-profiles/me/enroll",
        files={"file": ("broken.mp3", b"not audio at all" * 100, "audio/mpeg")},
        headers=bob,
    )
    assert garbage.status_code == 422 and "Could not read" in garbage.json()["error"]["message"]
    bad_type = await client.post(
        "/api/v1/speaker-profiles/me/enroll",
        files={"file": ("notes.txt", b"hello", "text/plain")},
        headers=bob,
    )
    assert bad_type.status_code == 422

    # The child process that runs the model is replaced by a synthetic voiceprint; the rest of
    # the request (upload, decode, length check, storage, audit, temp cleanup) is real.
    seen: list[Path] = []

    async def fake_compute(src: Path) -> EnrollmentEmbedding:
        seen.append(src)
        assert src.is_file()
        return EnrollmentEmbedding(
            vector=basis(3), speech_s=11.5, duration_s=12.0, windows=2, model=EMBEDDING_MODEL_ID
        )

    from meetmind.speakers import enrollment as enrollment_module

    monkeypatch.setattr(enrollment_module, "compute_enrollment_embedding", fake_compute)
    enrolled = await client.post(
        "/api/v1/speaker-profiles/me/enroll",
        files={"file": ("sample.webm", wav_bytes(12), "audio/webm")},
        headers=bob,
    )
    assert enrolled.status_code == 200, enrolled.text
    assert enrolled.json()["profile"]["sample_count"] == 1
    assert enrolled.json()["profile"]["enrollment_samples"] == 1
    assert seen and not seen[0].exists()  # raw sample deleted after embedding

    # Org admins see who has a profile, never a vector, and cannot enroll anyone.
    listed = await client.get("/api/v1/speaker-profiles")
    assert listed.status_code == 200
    rows = listed.json()
    assert [r["user_name"] for r in rows] == ["Bob"]
    dumped = json.dumps(rows)
    assert "embedding" not in rows[0] and "vector" not in dumped and "0.0, " not in dumped
    assert (await client.get("/api/v1/speaker-profiles", headers=bob)).status_code == 403
    admin_enroll = await client.post(
        f"/api/v1/speaker-profiles/{rows[0]['id']}/enroll", files=files
    )
    assert admin_enroll.status_code in (404, 405)
    admin_me = (await client.get("/api/v1/speaker-profiles/me")).json()
    assert admin_me["profile"] is None  # the admin's own (empty) state, not Bob's

    # The person deletes their profile: every embedding goes, the deletion is audited.
    assert await _count(SpeakerEmbedding) == 1
    deleted = await client.delete("/api/v1/speaker-profiles/me", headers=bob)
    assert deleted.status_code == 204
    assert await _count(SpeakerEmbedding) == 0 and await _count(SpeakerProfile) == 0
    actions = await _audit_actions()
    for action in (
        "speaker_profile.consent_given",
        "speaker_profile.enrolled",
        "speaker_profile.deleted",
    ):
        assert action in actions
    assert (await client.delete("/api/v1/speaker-profiles/me", headers=bob)).status_code == 404

    # Admin deletion of someone else's profile.
    await client.post(
        "/api/v1/speaker-profiles/me/consent",
        json={"consent_text_version": CONSENT_VERSION},
        headers=bob,
    )
    await _store_sample(bob_id, basis(4))
    pid = (await client.get("/api/v1/speaker-profiles")).json()[0]["id"]
    assert (await client.delete(f"/api/v1/speaker-profiles/{pid}", headers=bob)).status_code == 403
    assert (await client.delete(f"/api/v1/speaker-profiles/{pid}")).status_code == 204
    assert await _count(SpeakerEmbedding) == 0
    assert admin["id"]


async def _seed_meeting(owner_id: str) -> str:
    async with get_session_factory()() as session:
        org_id = await session.scalar(select(User.org_id).where(User.id == owner_id))
        assert org_id
        meeting = Meeting(
            org_id=org_id,
            owner_user_id=owner_id,
            title="Design review",
            duration_s=60.0,
            status=MeetingStatus.ready,
        )
        session.add(meeting)
        await session.flush()
        names = [
            ("SPEAKER_00", "Speaker 1", SpeakerSource.diarization),
            ("SPEAKER_01", "Alice (renamed)", SpeakerSource.manual),
            ("SPEAKER_02", "Speaker 3", SpeakerSource.diarization),
            ("SPEAKER_03", "Speaker 4", SpeakerSource.diarization),
        ]
        for n, (key, name, source) in enumerate(names):
            session.add(
                MeetingSpeaker(
                    meeting_id=meeting.id, key=key, display_name=name, source=source, order_index=n
                )
            )
        await session.commit()
        return meeting.id


async def _identify(meeting_id: str, vectors: dict[str, np.ndarray]) -> dict[str, Any]:
    async with get_session_factory()() as session:
        meeting = await session.get(Meeting, meeting_id)
        assert meeting is not None
        speakers = list(
            (
                await session.scalars(
                    select(MeetingSpeaker)
                    .where(MeetingSpeaker.meeting_id == meeting_id)
                    .order_by(MeetingSpeaker.order_index)
                )
            ).all()
        )
        profiles = await profile_svc.load_active_profiles(session, meeting.org_id)
        windows = {k: [(0.0, 5.0), (10.0, 14.0)] for k in vectors}
        metrics = await apply_identification(
            session,
            meeting_id=meeting_id,
            settings=get_settings(),
            speakers=speakers,
            vectors=vectors,
            windows=windows,
            profiles=profiles,
        )
        await session.commit()
        return metrics


async def _speakers(client: httpx.AsyncClient, meeting_id: str) -> dict[str, dict[str, Any]]:
    res = await client.get(f"/api/v1/meetings/{meeting_id}/speakers")
    assert res.status_code == 200, res.text
    return {s["key"]: s for s in res.json()}


async def test_identification_feedback_and_retention(client: httpx.AsyncClient) -> None:
    admin = await _setup(client)
    bob_id, bob = await _invite(client, "bob@example.com", "Bob")
    carol_id, carol = await _invite(client, "carol@example.com", "Carol")
    for headers in ({}, bob, carol):
        res = await client.post(
            "/api/v1/speaker-profiles/me/consent",
            json={"consent_text_version": CONSENT_VERSION},
            headers=headers,
        )
        assert res.status_code == 200
    admin_pid = await _store_sample(admin["id"], basis(0))
    bob_pid = await _store_sample(bob_id, basis(1))
    carol_pid = await _store_sample(carol_id, basis(5))
    meeting_id = await _seed_meeting(admin["id"])

    centroids = {
        "SPEAKER_00": mix(basis(0), basis(9), 0.82),  # Admin's voice
        "SPEAKER_01": mix(basis(1), basis(9), 0.95),  # Bob's voice, but a user renamed it
        "SPEAKER_02": mix(basis(5), basis(10), 0.40),  # Carol-ish, below the threshold
        "SPEAKER_03": basis(11),  # nobody enrolled
    }
    metrics = await _identify(meeting_id, centroids)
    assert metrics["profiles"] == 3 and metrics["matched"] == 1
    assert metrics["best_scores"]["SPEAKER_01"] == pytest.approx(0.95, abs=1e-3)
    s = await _speakers(client, meeting_id)
    assert s["SPEAKER_00"]["display_name"] == "Admin" and s["SPEAKER_00"]["source"] == "voiceprint"
    assert s["SPEAKER_00"]["user_id"] == admin["id"]
    assert s["SPEAKER_00"]["confidence"] == pytest.approx(0.82, abs=1e-3)
    # The renamed speaker keeps the user's name and is not attributed to Bob.
    assert s["SPEAKER_01"]["display_name"] == "Alice (renamed)"
    assert s["SPEAKER_01"]["source"] == "manual" and s["SPEAKER_01"]["user_id"] is None
    assert s["SPEAKER_02"]["source"] == "diarization" and s["SPEAKER_02"]["user_id"] is None
    assert await _count(MeetingSpeakerEmbedding) == 4

    # Feedback: the user says Speaker 3 is Carol -> learned as a confirmed sample (score 0.40 is
    # below the match threshold but above the learning floor).
    sid = {k: v["id"] for k, v in s.items()}
    assigned = await client.patch(
        f"/api/v1/meetings/{meeting_id}/speakers/{sid['SPEAKER_02']}", json={"user_id": carol_id}
    )
    assert assigned.status_code == 200, assigned.text
    assert await _count(SpeakerEmbedding, SpeakerEmbedding.profile_id == carol_pid) == 2
    assert "speaker_profile.sample_learned" in await _audit_actions()
    # Idempotent: assigning again does not add another copy.
    await client.patch(
        f"/api/v1/meetings/{meeting_id}/speakers/{sid['SPEAKER_02']}", json={"clear_user": True}
    )
    await client.patch(
        f"/api/v1/meetings/{meeting_id}/speakers/{sid['SPEAKER_02']}", json={"user_id": carol_id}
    )
    assert await _count(SpeakerEmbedding, SpeakerEmbedding.profile_id == carol_pid) == 2
    # Assigning a clearly different voice to Bob is a naming decision, not a sample.
    await client.patch(
        f"/api/v1/meetings/{meeting_id}/speakers/{sid['SPEAKER_03']}", json={"user_id": bob_id}
    )
    assert await _count(SpeakerEmbedding, SpeakerEmbedding.profile_id == bob_pid) == 1
    # Dave consented but never recorded a sample: another user's assignment must not create his
    # voiceprint (nobody enrolls someone else), even when nothing contradicts it.
    dave_id, dave = await _invite(client, "dave@example.com", "Dave")
    res = await client.post(
        "/api/v1/speaker-profiles/me/consent",
        json={"consent_text_version": CONSENT_VERSION},
        headers=dave,
    )
    assert res.status_code == 200
    dave_pid = res.json()["id"]
    to_dave = await client.patch(
        f"/api/v1/meetings/{meeting_id}/speakers/{sid['SPEAKER_03']}", json={"user_id": dave_id}
    )
    assert to_dave.status_code == 200, to_dave.text
    assert await _count(SpeakerEmbedding, SpeakerEmbedding.profile_id == dave_pid) == 0

    # Rejecting the voiceprint match: unassign Speaker 1 -> anonymous again, never re-proposed.
    cleared = await client.patch(
        f"/api/v1/meetings/{meeting_id}/speakers/{sid['SPEAKER_00']}", json={"clear_user": True}
    )
    after = {r["key"]: r for r in cleared.json()}
    assert after["SPEAKER_00"]["display_name"] == "Speaker 1"
    assert after["SPEAKER_00"]["source"] == "diarization" and after["SPEAKER_00"]["user_id"] is None
    async with get_session_factory()() as session:
        row = await session.scalar(
            select(MeetingSpeakerEmbedding).where(
                MeetingSpeakerEmbedding.meeting_id == meeting_id,
                MeetingSpeakerEmbedding.speaker_key == "SPEAKER_00",
            )
        )
        assert row is not None and row.rejected_profile_ids == [admin_pid]
    again = await _identify(meeting_id, centroids)
    assert again["matched"] == 0  # Speaker 3/4 are manual now, Speaker 1 rejected Admin
    s2 = await _speakers(client, meeting_id)
    assert s2["SPEAKER_00"]["user_id"] is None
    assert s2["SPEAKER_02"]["user_id"] == carol_id and s2["SPEAKER_02"]["source"] == "manual"
    # A later manual assignment of the rejected pair is honoured but never learned.
    await client.patch(
        f"/api/v1/meetings/{meeting_id}/speakers/{sid['SPEAKER_00']}", json={"user_id": admin["id"]}
    )
    assert await _count(SpeakerEmbedding, SpeakerEmbedding.profile_id == admin_pid) == 1

    # Retention: Bob's profile expires -> purged with its embeddings and audited.
    async with get_session_factory()() as session:
        bob_profile = await session.get(SpeakerProfile, bob_pid)
        assert bob_profile is not None
        bob_profile.retention_until = utcnow() - timedelta(days=1)
        await session.commit()
    async with get_session_factory()() as session:
        purged = await profile_svc.purge_expired(session, utcnow())
        await session.commit()
    assert purged == 1
    assert await _count(SpeakerProfile, SpeakerProfile.id == bob_pid) == 0
    assert await _count(SpeakerEmbedding, SpeakerEmbedding.profile_id == bob_pid) == 0
    async with get_session_factory()() as session:
        metas = (
            await session.scalars(
                select(AuditLog.meta).where(AuditLog.action == "speaker_profile.deleted")
            )
        ).all()
    assert any(m.get("reason") == "retention_expired" for m in metas)
    # Unmatched centroids older than the centroid retention are dropped too.
    async with get_session_factory()() as session:
        await session.execute(
            MeetingSpeakerEmbedding.__table__.update().values(
                created_at=utcnow() - timedelta(days=400)
            )
        )
        await session.commit()
    async with get_session_factory()() as session:
        assert await profile_svc.purge_expired(session, utcnow()) == 0
        await session.commit()
    assert await _count(MeetingSpeakerEmbedding) == 0

    # Learning stops under an outdated consent text or a lapsed retention date.
    async with get_session_factory()() as session:
        carol_profile = await session.get(SpeakerProfile, carol_pid)
        assert carol_profile is not None
        carol_profile.consent_version = "2000-01-01.v0"
        learned = await profile_svc.add_confirmed_sample(
            session,
            carol_profile,
            basis(5),
            meeting_id=meeting_id,
            speaker_key="SPEAKER_03",
            duration_s=9.0,
            actor_user_id=admin["id"],
        )
        assert learned is None
        carol_profile.consent_version = CONSENT_VERSION
        carol_profile.retention_until = utcnow() - timedelta(minutes=1)
        expired = await profile_svc.add_confirmed_sample(
            session,
            carol_profile,
            basis(5),
            meeting_id=meeting_id,
            speaker_key="SPEAKER_03",
            duration_s=9.0,
            actor_user_id=admin["id"],
        )
        assert expired is None
        await session.rollback()

    # Deleting a meeting deletes the samples learned from it.
    assert await _count(SpeakerEmbedding, SpeakerEmbedding.meeting_id == meeting_id) == 1
    assert (await client.delete(f"/api/v1/meetings/{meeting_id}")).status_code in (200, 204)
    assert await _count(SpeakerEmbedding, SpeakerEmbedding.meeting_id == meeting_id) == 0
    assert carol  # Carol's token was used for consent


async def test_identify_stage_skips_with_reasons(client: httpx.AsyncClient) -> None:
    admin = await _setup(client)
    meeting_id = await _seed_meeting(admin["id"])

    async def run_stage() -> dict[str, Any]:
        async with get_session_factory()() as session:
            meeting = await session.get(Meeting, meeting_id)
            assert meeting is not None
            job = Job(org_id=meeting.org_id, meeting_id=meeting.id, status=JobStatus.succeeded)
            session.add(job)
            await session.flush()

            async def progress(pct: float, message: str | None = None) -> None:
                return None

            ctx = StageContext(
                job=job,
                meeting=meeting,
                settings=get_settings(),
                storage=get_storage(),
                session=session,
                work_dir=Path(get_settings().work_dir),
                progress=progress,
                device="cpu",
                device_reason="test",
            )
            return await IdentifySpeakersStage().run(ctx)

    with pytest.raises(StageSkipped) as no_audio:
        await run_stage()
    assert "normalized" in no_audio.value.reason

    storage = get_storage()
    async with get_session_factory()() as session:
        meeting = await session.get(Meeting, meeting_id)
        assert meeting is not None
        key = f"orgs/{meeting.org_id}/meetings/{meeting_id}/normalized.wav"
        stored = storage.put_bytes(key, wav_bytes(2), content_type="audio/wav")
        session.add(
            Recording(
                meeting_id=meeting_id,
                kind=RecordingKind.normalized,
                storage_key=stored.key,
                size_bytes=stored.size_bytes,
                channel_map={"mode": "mixed"},
            )
        )
        await session.commit()
    with pytest.raises(StageSkipped) as no_diar:
        await run_stage()
    assert "diarization" in no_diar.value.reason

    async with get_session_factory()() as session:
        meeting = await session.get(Meeting, meeting_id)
        assert meeting is not None
        payload = json.dumps(
            {"version": 1, "num_speakers": 1, "exclusive": [], "overlapping": []}
        ).encode()
        stored = storage.put_bytes(
            f"orgs/{meeting.org_id}/meetings/{meeting_id}/diarization.json", payload
        )
        session.add(
            Recording(
                meeting_id=meeting_id,
                kind=RecordingKind.diarization,
                storage_key=stored.key,
                size_bytes=stored.size_bytes,
            )
        )
        await session.commit()
    with pytest.raises(StageSkipped) as no_profiles:
        await run_stage()
    assert "no enrolled voice profiles" in no_profiles.value.reason
    assert no_profiles.value.metrics == {"profiles": 0}
    assert await _count(MeetingSpeakerEmbedding) == 0  # nothing computed without profiles
