"""Phase 7 end to end: API keys, share links, retention, usage, /metrics, OIDC sign-in, calendar
sync and auto-join. Third-party services (identity provider, calendar host) are served by
httpx.MockTransport; everything else is the real application against Postgres and Redis."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from joserfc import jwt as jose_jwt
from joserfc.jwk import RSAKey
from sqlalchemy import func, select, update

from meetmind.auth import oidc
from meetmind.calendar import fetch as calendar_fetch
from meetmind.core.ids import new_id
from meetmind.core.settings import get_settings
from meetmind.db.models import (
    ActionItem,
    ApiKey,
    AuditLog,
    CalendarConnection,
    CalendarEvent,
    Job,
    JobKind,
    JobStage,
    JobStatus,
    Meeting,
    MeetingIntelligence,
    MeetingSpeaker,
    MeetingStatus,
    Recording,
    RecordingKind,
    ShareLink,
    SpeakerSource,
    StageStatus,
    TranscriptKind,
    TranscriptSegment,
    TranscriptVersion,
    User,
)
from meetmind.db.session import get_session_factory
from meetmind.storage import get_storage
from meetmind.storage.factory import meeting_prefix

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("truncate_db")]

ADMIN = {
    "org_name": "FlowIQ",
    "email": "admin@example.com",
    "name": "Admin",
    "password": "AdminPassw0rd!",
}
AUDIO = b"ID3" + bytes(range(256)) * 40  # stands in for an MP3; served byte for byte


async def _setup(client: httpx.AsyncClient) -> dict[str, Any]:
    res = await client.post("/api/v1/auth/setup", json=ADMIN)
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['access_token']}"
    return res.json()


async def _invite_member(client: httpx.AsyncClient, email: str, team_id: str | None = None) -> str:
    """Invite + accept; returns the member's access token. Keeps the admin header on client."""
    body: dict[str, Any] = {"email": email}
    if team_id:
        body.update(team_id=team_id, team_role="member")
    invite = await client.post("/api/v1/invites", json=body)
    assert invite.status_code == 201, invite.text
    token = invite.json()["link"].rsplit("/", 1)[-1]
    accepted = await client.post(
        f"/api/v1/auth/invites/{token}/accept",
        json={"name": email.split("@")[0], "password": "MemberPassw0rd!"},
        headers={"Authorization": ""},
    )
    assert accepted.status_code == 200, accepted.text
    return accepted.json()["access_token"]


async def _seed_meeting(
    user_id: str,
    *,
    title: str = "Kickoff",
    age_days: float = 0,
    duration_s: float = 1800.0,
    team_id: str | None = None,
) -> str:
    """A processed meeting: transcript, speakers, notes, an action item, original audio and
    peaks in storage, and a succeeded job with stage timings."""
    storage = get_storage()
    when = datetime.now(UTC) - timedelta(days=age_days)
    async with get_session_factory()() as session:
        org_id = await session.scalar(select(User.org_id).where(User.id == user_id))
        assert org_id
        meeting = Meeting(
            org_id=org_id,
            owner_user_id=user_id,
            team_id=team_id,
            title=title,
            starts_at=when,
            duration_s=duration_s,
            status=MeetingStatus.ready,
        )
        session.add(meeting)
        await session.flush()
        meeting.created_at = when
        version = TranscriptVersion(
            meeting_id=meeting.id, kind=TranscriptKind.asr_raw, is_current=True, stats={}
        )
        session.add(version)
        await session.flush()
        for n, key in enumerate(("SPEAKER_00", "SPEAKER_01")):
            session.add(
                MeetingSpeaker(
                    meeting_id=meeting.id,
                    key=key,
                    display_name=("Alice", "Bob")[n],
                    source=SpeakerSource.diarization,
                    order_index=n,
                    color_index=n,
                )
            )
        for i, (start, end, key, text) in enumerate(
            [
                (0.0, 4.0, "SPEAKER_00", "Welcome to the kickoff."),
                (4.5, 9.0, "SPEAKER_01", "I will send the budget by Friday."),
            ]
        ):
            session.add(
                TranscriptSegment(
                    version_id=version.id,
                    idx=i,
                    start_s=start,
                    end_s=end,
                    text=text,
                    speaker_key=key,
                )
            )
        intel = MeetingIntelligence(
            meeting_id=meeting.id,
            version_id=version.id,
            is_current=True,
            provider="ollama",
            model="qwen3.5:2b",
            prompt_version="v1",
            payload={
                "overview": "Kickoff of the remote control project.",
                "key_points": ["Budget"],
            },
            tokens_in=1200,
            tokens_out=300,
            created_at=when,
        )
        session.add(intel)
        await session.flush()
        session.add(
            ActionItem(
                org_id=org_id,
                meeting_id=meeting.id,
                intelligence_id=intel.id,
                idx=0,
                text="Send the budget",
                owner_name="Bob",
                due_text="Friday",
                evidence_start_s=4.5,
            )
        )
        prefix = meeting_prefix(org_id, meeting.id)
        storage.put_bytes(f"{prefix}/original.mp3", AUDIO, content_type="audio/mpeg")
        peaks = {"version": 2, "length": 2, "min": [-10, -20], "max": [10, 20]}
        storage.put_bytes(f"{prefix}/peaks.json", json.dumps(peaks).encode())
        session.add_all(
            [
                Recording(
                    meeting_id=meeting.id,
                    kind=RecordingKind.original,
                    storage_key=f"{prefix}/original.mp3",
                    mime="audio/mpeg",
                    size_bytes=len(AUDIO),
                    original_filename="kickoff.mp3",
                ),
                Recording(
                    meeting_id=meeting.id,
                    kind=RecordingKind.peaks,
                    storage_key=f"{prefix}/peaks.json",
                    size_bytes=100,
                ),
            ]
        )
        began = when - timedelta(minutes=10)
        job = Job(
            org_id=org_id,
            meeting_id=meeting.id,
            kind=JobKind.process,
            status=JobStatus.succeeded,
            started_at=began,
            finished_at=began + timedelta(minutes=5),
        )
        session.add(job)
        await session.flush()
        for stage, seconds in (("asr", 60.0), ("diarize", 120.0)):
            session.add(
                JobStage(
                    job_id=job.id,
                    stage=stage,
                    status=StageStatus.done,
                    started_at=began,
                    finished_at=began + timedelta(seconds=seconds),
                )
            )
        await session.commit()
        return meeting.id


async def _audit_actions(org_only: bool = False) -> list[str]:
    async with get_session_factory()() as session:
        stmt = select(AuditLog.action)
        if org_only:
            stmt = stmt.where(AuditLog.org_id.is_not(None))
        return list((await session.scalars(stmt)).all())


# --- API keys ---------------------------------------------------------------------------------


async def test_api_keys_auth_scope_revoke_and_rate_limit(client: httpx.AsyncClient) -> None:
    await _setup(client)
    admin_auth = client.headers["Authorization"]
    read = await client.post("/api/v1/api-keys", json={"name": "Reporting", "scope": "read"})
    assert read.status_code == 201, read.text
    read_key = read.json()["key"]
    assert read_key.startswith(f"mm_{read.json()['prefix']}_")
    write = await client.post(
        "/api/v1/api-keys", json={"name": "Automation", "scope": "write", "expires_in_days": None}
    )
    write_key = write.json()["key"]
    assert write.json()["expires_at"] is None

    async with get_session_factory()() as session:
        stored = (await session.scalars(select(ApiKey))).all()
        assert all(read_key not in (k.key_hash, k.prefix) for k in stored)

    client.headers.pop("Authorization")
    as_read = {"Authorization": f"Bearer {read_key}"}
    me = await client.get("/api/v1/auth/me", headers=as_read)
    assert me.status_code == 200 and me.json()["user"]["email"] == ADMIN["email"]
    denied = await client.post("/api/v1/teams", json={"name": "Nope"}, headers=as_read)
    assert denied.status_code == 403
    assert "read-only" in denied.json()["error"]["message"]
    # Keys cannot manage keys (no privilege persistence through a leaked key).
    listing = await client.get("/api/v1/api-keys", headers=as_read)
    assert listing.status_code == 403
    created = await client.post(
        "/api/v1/teams", json={"name": "Via key"}, headers={"Authorization": f"Bearer {write_key}"}
    )
    assert created.status_code == 201, created.text
    in_url = await client.get(f"/api/v1/auth/me?token={read_key}")
    assert in_url.status_code == 401

    revoked = await client.delete(
        f"/api/v1/api-keys/{read.json()['id']}", headers={"Authorization": admin_auth}
    )
    assert revoked.status_code == 200
    after = await client.get("/api/v1/auth/me", headers=as_read)
    assert after.status_code == 401
    keys = await client.get("/api/v1/api-keys", headers={"Authorization": admin_auth})
    by_id = {k["id"]: k for k in keys.json()}
    assert by_id[read.json()["id"]]["active"] is False
    assert by_id[write.json()["id"]]["last_used_at"] is not None
    assert "key" not in by_id[write.json()["id"]]

    actions = await _audit_actions()
    for expected in (
        "api_key.created",
        "api_key.revoked",
        "auth.api_key_used",
        "auth.api_key_failed",
    ):
        assert expected in actions, expected

    # Brute force: failures are limited per IP like logins (10 per minute).
    bogus = {"Authorization": "Bearer mm_abcdefgh_" + "x" * 40}
    statuses = [(await client.get("/api/v1/auth/me", headers=bogus)).status_code for _ in range(12)]
    assert statuses[-1] == 429 and 401 in statuses


# --- Share links ------------------------------------------------------------------------------


async def test_share_links_access_expiry_revocation_audit(client: httpx.AsyncClient) -> None:
    admin = await _setup(client)
    meeting_id = await _seed_meeting(admin["user"]["id"])
    too_long = await client.post(
        f"/api/v1/meetings/{meeting_id}/shares", json={"expires_in_days": 31}
    )
    assert too_long.status_code == 422
    created = await client.post(
        f"/api/v1/meetings/{meeting_id}/shares",
        json={
            "expires_in_days": 7,
            "include_transcript": True,
            "include_notes": True,
            "include_audio": True,
        },
    )
    assert created.status_code == 201, created.text
    token = created.json()["token"]
    assert created.json()["url"].endswith(f"/share/{token}")
    notes_only = await client.post(
        f"/api/v1/meetings/{meeting_id}/shares",
        json={"expires_in_days": 1, "include_transcript": False, "include_audio": False},
    )
    notes_token = notes_only.json()["token"]

    admin_auth = client.headers.pop("Authorization")
    view = await client.get(f"/api/v1/share/{token}")
    assert view.status_code == 200, view.text
    body = view.json()
    assert body["title"] == "Kickoff" and body["org_name"] == "FlowIQ"
    assert body["notes"]["overview"].startswith("Kickoff")
    assert body["action_items"][0]["text"] == "Send the budget"
    assert [s["speaker"] for s in body["segments"]] == ["Alice", "Bob"]
    assert body["peaks"]["max"] == [10, 20]
    assert view.headers["cache-control"] == "no-store"
    audio = await client.get(body["audio"]["url"], headers={"Range": "bytes=0-9"})
    assert audio.status_code == 206 and audio.content == AUDIO[:10]

    limited = (await client.get(f"/api/v1/share/{notes_token}")).json()
    assert limited["segments"] == [] and limited["audio"] is None and limited["notes"]

    assert (await client.get("/api/v1/share/not-a-real-token")).status_code == 404

    client.headers["Authorization"] = admin_auth
    links = await client.get(f"/api/v1/meetings/{meeting_id}/shares")
    first = next(link for link in links.json() if link["id"] == created.json()["id"])
    assert first["view_count"] == 1 and first["active"] is True
    assert "token" not in first

    # A team member who can view but not edit the meeting cannot share it.
    team = await client.post("/api/v1/teams", json={"name": "Sales"})
    team_id = team.json()["id"]
    await client.patch(f"/api/v1/meetings/{meeting_id}", json={"team_id": team_id})
    member_token = await _invite_member(client, "member@example.com", team_id)
    member = {"Authorization": f"Bearer {member_token}"}
    assert (await client.get(f"/api/v1/meetings/{meeting_id}", headers=member)).status_code == 200
    forbidden = await client.post(
        f"/api/v1/meetings/{meeting_id}/shares", json={"expires_in_days": 3}, headers=member
    )
    assert forbidden.status_code == 403

    # Expiry: moving expires_at into the past makes the link dead.
    async with get_session_factory()() as session:
        await session.execute(
            update(ShareLink)
            .where(ShareLink.id == notes_only.json()["id"])
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await session.commit()
    assert (await client.get(f"/api/v1/share/{notes_token}")).status_code == 404

    revoke = await client.delete(f"/api/v1/meetings/{meeting_id}/shares/{created.json()['id']}")
    assert revoke.status_code == 200
    assert (await client.get(f"/api/v1/share/{token}")).status_code == 404

    actions = await _audit_actions()
    assert actions.count("share.viewed") == 2
    assert {"share.created", "share.revoked"} <= set(actions)


# --- Retention --------------------------------------------------------------------------------


async def test_retention_deletes_old_meetings_and_storage(client: httpx.AsyncClient) -> None:
    admin = await _setup(client)
    user_id = admin["user"]["id"]
    old_id = await _seed_meeting(user_id, title="Old", age_days=60)
    new_id_ = await _seed_meeting(user_id, title="New", age_days=2)
    storage = get_storage()
    async with get_session_factory()() as session:
        org_id = await session.scalar(select(User.org_id).where(User.id == user_id))
        # An expired share link and an API key revoked long ago are purged too.
        session.add(
            ShareLink(
                org_id=org_id,
                meeting_id=new_id_,
                token_hash="0" * 64,
                expires_at=datetime.now(UTC) - timedelta(days=1),
            )
        )
        session.add(
            ApiKey(
                org_id=org_id,
                user_id=user_id,
                name="old",
                prefix="zzzzzzzz",
                key_hash="1" * 64,
                revoked_at=datetime.now(UTC) - timedelta(days=120),
            )
        )
        await session.commit()
    assert org_id
    old_key = f"{meeting_prefix(org_id, old_id)}/original.mp3"
    assert storage.exists(old_key)

    current = await client.get("/api/v1/admin/retention")
    assert current.json()["retention_days"] is None
    assert current.json()["meetings_affected_now"] == 0
    updated = await client.put("/api/v1/admin/retention", json={"retention_days": 30})
    assert updated.status_code == 200 and updated.json()["meetings_affected_now"] == 1
    assert (
        await client.put("/api/v1/admin/retention", json={"retention_days": 0})
    ).status_code == 422

    run = await client.post("/api/v1/admin/retention/run")
    assert run.status_code == 200, run.text
    report = run.json()
    assert report["meetings_deleted"] == 1 and report["objects_deleted"] >= 2
    assert report["share_links_purged"] == 1 and report["api_keys_purged"] == 1
    assert report["errors"] == []

    assert not storage.exists(old_key)
    assert storage.exists(f"{meeting_prefix(org_id, new_id_)}/original.mp3")
    async with get_session_factory()() as session:
        assert await session.get(Meeting, old_id) is None
        assert await session.get(Meeting, new_id_) is not None
        orphan_segments = await session.scalar(
            select(func.count())
            .select_from(TranscriptVersion)
            .where(TranscriptVersion.meeting_id == old_id)
        )
        assert orphan_segments == 0
    actions = await _audit_actions()
    assert {"meeting.retention_deleted", "org.retention_changed", "retention.run_requested"} <= set(
        actions
    )
    after = await client.get("/api/v1/admin/retention")
    assert after.json()["last_run_at"] is not None and after.json()["meetings_affected_now"] == 0


async def test_retention_run_now_is_limited_to_the_admins_org(client: httpx.AsyncClient) -> None:
    from meetmind.db.models import Organization
    from meetmind.retention.service import run_retention

    admin = await _setup(client)
    async with get_session_factory()() as session:
        other = Organization(name="Other", slug="other-org", settings={"retention_days": 30})
        session.add(other)
        await session.flush()
        stranger = User(org_id=other.id, email="someone@other.example", name="Someone")
        session.add(stranger)
        await session.commit()
        stranger_id, other_id = stranger.id, other.id
    other_old = await _seed_meeting(stranger_id, title="Other org, old", age_days=60)
    own_old = await _seed_meeting(admin["user"]["id"], title="Own, old", age_days=60)
    async with get_session_factory()() as session:
        session.add(
            ShareLink(
                org_id=other_id,
                meeting_id=other_old,
                token_hash="2" * 64,
                expires_at=datetime.now(UTC) - timedelta(days=1),
            )
        )
        await session.commit()

    assert (
        await client.put("/api/v1/admin/retention", json={"retention_days": 30})
    ).status_code == 200
    run = await client.post("/api/v1/admin/retention/run")
    assert run.status_code == 200, run.text
    report = run.json()
    # Only this organization's meeting; the other org's meeting and share link are untouched,
    # and voice-profile expiry (instance-wide) is left to the daily run.
    assert report["meetings_deleted"] == 1 and report["share_links_purged"] == 0
    assert report["speaker_profiles_purged"] is None
    async with get_session_factory()() as session:
        assert await session.get(Meeting, own_old) is None
        assert await session.get(Meeting, other_old) is not None
        assert await session.scalar(select(func.count()).select_from(ShareLink)) == 1

    # The instance-wide run (worker / CLI) applies the other org's own policy (its expired
    # share link goes with the meeting through the cascade).
    everything = await run_retention(get_session_factory())
    assert everything.meetings_deleted == 1 and everything.errors == []
    assert everything.speaker_profiles_purged == 0
    async with get_session_factory()() as session:
        assert await session.get(Meeting, other_old) is None
        assert await session.scalar(select(func.count()).select_from(ShareLink)) == 0


# --- Usage and metrics ------------------------------------------------------------------------


async def test_usage_numbers_and_metrics(client: httpx.AsyncClient, monkeypatch: Any) -> None:
    admin = await _setup(client)
    team = await client.post("/api/v1/teams", json={"name": "Platform"})
    team_id = team.json()["id"]
    await _seed_meeting(admin["user"]["id"], title="A", duration_s=3600, team_id=team_id)
    await _seed_meeting(admin["user"]["id"], title="B", duration_s=1800)
    async with get_session_factory()() as session:
        meeting = await session.scalar(select(Meeting).where(Meeting.title == "B"))
        assert meeting
        session.add(Job(org_id=meeting.org_id, meeting_id=meeting.id, status=JobStatus.failed))
        session.add(Job(org_id=meeting.org_id, meeting_id=meeting.id, status=JobStatus.queued))
        await session.commit()

    res = await client.get("/api/v1/admin/usage")
    assert res.status_code == 200, res.text
    usage = res.json()
    month = datetime.now(UTC).strftime("%Y-%m")
    by_team = {m["team_name"]: m for m in usage["months"] if m["month"] == month}
    assert by_team["Platform"]["audio_hours"] == 1.0
    assert by_team["No team (private)"]["audio_hours"] == 0.5
    assert usage["meetings_created"] == 2
    assert usage["jobs_by_status"] == {"succeeded": 2, "failed": 1, "queued": 1}
    assert usage["failure_rate"] == pytest.approx(1 / 3, abs=1e-3)
    stages = {s["stage"]: s for s in usage["stage_timings"]}
    assert stages["asr"]["avg_s"] == 60.0 and stages["diarize"]["max_s"] == 120.0
    assert usage["llm_tokens_in"] == 2400 and usage["llm_tokens_out"] == 600
    assert usage["storage_bytes"] == 2 * (len(AUDIO) + 100)
    assert usage["queue_depth"] == 1
    assert "from" in usage

    member_token = await _invite_member(client, "viewer@example.com")
    denied = await client.get(
        "/api/v1/admin/usage", headers={"Authorization": f"Bearer {member_token}"}
    )
    assert denied.status_code == 403

    metrics = await client.get("/metrics")
    assert metrics.status_code == 200
    text = metrics.text
    assert 'meetmind_jobs{status="queued"} 1' in text
    assert "meetmind_queue_depth 1" in text
    assert 'meetmind_stage_duration_seconds_count{stage="asr"} 2' in text
    assert 'meetmind_stage_duration_seconds_sum{stage="diarize"} 240' in text
    assert 'meetmind_meetings{status="ready"} 2' in text

    monkeypatch.setattr(get_settings(), "metrics_token", "scrape-secret")
    client.headers.pop("Authorization")
    assert (await client.get("/metrics")).status_code == 401
    wrong = await client.get("/metrics", headers={"Authorization": "Bearer nope"})
    assert wrong.status_code == 401
    ok = await client.get("/metrics", headers={"Authorization": "Bearer scrape-secret"})
    assert ok.status_code == 200


# --- OIDC -------------------------------------------------------------------------------------

GOOGLE_ISSUER = "https://accounts.google.com"
CLIENT_ID = "meetmind-test.apps.googleusercontent.com"


class FakeGoogle:
    """Discovery, JWKS and token endpoint of an identity provider, signing with a local key."""

    def __init__(self) -> None:
        self.key = RSAKey.generate_key(2048)
        self.nonce: str | None = None
        self.email = "admin@example.com"
        self.sub = "google-sub-1"
        self.audience = CLIENT_ID
        self.token_requests: list[dict[str, str]] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": GOOGLE_ISSUER,
                    "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
                    "token_endpoint": "https://oauth2.googleapis.com/token",
                    "jwks_uri": "https://www.googleapis.com/oauth2/v3/certs",
                },
            )
        if path == "/oauth2/v3/certs":
            public = self.key.as_dict(private=False)
            public["kid"] = "test-key"
            return httpx.Response(200, json={"keys": [public]})
        if path == "/token":
            form = dict(httpx.QueryParams(request.content.decode()))
            self.token_requests.append(form)
            if form.get("code") != "good-code" or not form.get("code_verifier"):
                return httpx.Response(400, json={"error": "invalid_grant"})
            now = int(time.time())
            claims = {
                "iss": GOOGLE_ISSUER,
                "aud": self.audience,
                "sub": self.sub,
                "email": self.email,
                "email_verified": True,
                "name": "Admin Person",
                "iat": now,
                "exp": now + 600,
                "nonce": self.nonce,
            }
            id_token = jose_jwt.encode({"alg": "RS256", "kid": "test-key"}, claims, self.key)
            return httpx.Response(
                200,
                json={
                    "access_token": "at",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "id_token": id_token,
                },
            )
        return httpx.Response(404)


async def _oidc_login(client: httpx.AsyncClient, idp: FakeGoogle, code: str = "good-code") -> str:
    start = await client.get("/api/v1/auth/oidc/google/start", params={"next": "/meetings"})
    assert start.status_code == 303, start.text
    authorize = httpx.URL(start.headers["location"])
    assert authorize.host == "accounts.google.com"
    params = dict(authorize.params)
    assert params["code_challenge_method"] == "S256" and params["client_id"] == CLIENT_ID
    idp.nonce = params["nonce"]
    callback = await client.get(
        "/api/v1/auth/oidc/google/callback", params={"code": code, "state": params["state"]}
    )
    assert callback.status_code == 303, callback.text
    return callback.headers["location"]


async def test_oidc_google_sign_in(client: httpx.AsyncClient, monkeypatch: Any) -> None:
    await _setup(client)
    client.headers.pop("Authorization")
    idp = FakeGoogle()
    settings = get_settings()
    monkeypatch.setattr(settings, "oidc_google_client_id", CLIENT_ID)
    monkeypatch.setattr(settings, "oidc_google_client_secret", "test-secret")
    monkeypatch.setattr(oidc, "_transport", idp.transport())
    monkeypatch.setattr(oidc, "_cache", {})

    providers = await client.get("/api/v1/auth/providers")
    assert [p["id"] for p in providers.json()] == ["google"]

    location = await _oidc_login(client, idp)
    target = httpx.URL(location)
    assert target.path == "/login" and "access_token" not in location
    code = dict(target.params)["oidc_code"]
    assert dict(target.params)["next"] == "/meetings"
    assert idp.token_requests[-1]["client_secret"] == "test-secret"

    exchanged = await client.post("/api/v1/auth/oidc/exchange", json={"code": code})
    assert exchanged.status_code == 200, exchanged.text
    access = exchanged.json()["access_token"]
    assert exchanged.json()["user"]["email"] == ADMIN["email"]
    assert "mm_refresh" in exchanged.headers.get("set-cookie", "")
    me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert me.status_code == 200
    # The session is a normal one: the refresh cookie rotates.
    refreshed = await client.post("/api/v1/auth/refresh")
    assert refreshed.status_code == 200, refreshed.text
    # The one-time code is single use.
    again = await client.post("/api/v1/auth/oidc/exchange", json={"code": code})
    assert again.status_code == 401

    async with get_session_factory()() as session:
        from meetmind.db.models import AuthIdentity

        link = await session.scalar(select(AuthIdentity))
        assert link is not None and link.provider_subject == "google-sub-1"
        assert link.issuer == GOOGLE_ISSUER

    # Second sign-in goes through the identity link.
    location = await _oidc_login(client, idp)
    assert "oidc_code=" in location

    # Failure modes redirect with a reason and are audited.
    idp.audience = "someone-else"
    assert "oidc_error=token_invalid" in await _oidc_login(client, idp)
    idp.audience = CLIENT_ID
    idp.email, idp.sub = "stranger@example.com", "google-sub-2"
    assert "oidc_error=not_invited" in await _oidc_login(client, idp)
    assert "oidc_error=token_exchange_failed" in await _oidc_login(client, idp, code="bad-code")
    # The state cookie is single use: a replayed callback has no state at all.
    replay = await client.get(
        "/api/v1/auth/oidc/google/callback", params={"code": "good-code", "state": "forged"}
    )
    assert "oidc_error=state_missing" in replay.headers["location"]
    await client.get("/api/v1/auth/oidc/google/start")
    tampered = await client.get(
        "/api/v1/auth/oidc/google/callback", params={"code": "good-code", "state": "forged"}
    )
    assert "oidc_error=state_invalid" in tampered.headers["location"]

    async with get_session_factory()() as session:
        failures = await session.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.action == "auth.login_failed")
        )
        logins = (
            await session.scalars(select(AuditLog.meta).where(AuditLog.action == "auth.login"))
        ).all()
    assert (failures or 0) >= 3
    assert any(m.get("method") == "oidc" for m in logins)


async def test_oidc_unknown_user_and_auto_provision(
    client: httpx.AsyncClient, monkeypatch: Any
) -> None:
    await _setup(client)
    client.headers.pop("Authorization")
    idp = FakeGoogle()
    idp.email = "newcomer@example.com"
    settings = get_settings()
    monkeypatch.setattr(settings, "oidc_google_client_id", CLIENT_ID)
    monkeypatch.setattr(settings, "oidc_google_client_secret", "test-secret")
    monkeypatch.setattr(oidc, "_transport", idp.transport())
    monkeypatch.setattr(oidc, "_cache", {})
    assert "oidc_error=not_invited" in await _oidc_login(client, idp)

    monkeypatch.setattr(settings, "oidc_auto_provision", True)
    monkeypatch.setattr(settings, "oidc_allowed_domains", ["other.com"])
    assert "oidc_error=domain_not_allowed" in await _oidc_login(client, idp)
    monkeypatch.setattr(settings, "oidc_allowed_domains", ["example.com"])
    location = await _oidc_login(client, idp)
    code = dict(httpx.URL(location).params)["oidc_code"]
    exchanged = await client.post("/api/v1/auth/oidc/exchange", json={"code": code})
    assert exchanged.status_code == 200, exchanged.text
    user = exchanged.json()["user"]
    assert user["email"] == "newcomer@example.com" and user["is_org_admin"] is False
    assert "user.provisioned_oidc" in await _audit_actions()


# --- Calendar ---------------------------------------------------------------------------------


def _ics(now: datetime) -> str:
    fmt = "%Y%m%dT%H%M%SZ"
    soon = (now + timedelta(minutes=1)).replace(microsecond=0)
    later = (now + timedelta(hours=3)).replace(microsecond=0)
    daily = (now - timedelta(days=1) + timedelta(minutes=1)).replace(microsecond=0)
    return "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//MeetMind tests//EN",
            "BEGIN:VEVENT",
            "UID:sync-daily@example.com",
            "SUMMARY:Daily sync",
            f"DTSTART:{daily.strftime(fmt)}",
            f"DTEND:{(daily + timedelta(minutes=15)).strftime(fmt)}",
            "RRULE:FREQ=DAILY;COUNT=10",
            "DESCRIPTION:Microsoft Teams meeting\\nJoin: https://teams.microsoft.com/l/meetup-join"
            "/19%3ameeting_YWJj%40thread.v2/0?context=%7b%22Tid%22%3a%22t-1%22%7d",
            "END:VEVENT",
            "BEGIN:VEVENT",
            "UID:design-review@example.com",
            "SUMMARY:Design review",
            f"DTSTART:{later.strftime(fmt)}",
            f"DTEND:{(later + timedelta(hours=1)).strftime(fmt)}",
            "LOCATION:https://meet.google.com/abc-defg-hij",
            "END:VEVENT",
            "BEGIN:VEVENT",
            "UID:lunch@example.com",
            "SUMMARY:Lunch",
            f"DTSTART:{(soon + timedelta(hours=2)).strftime(fmt)}",
            f"DTEND:{(soon + timedelta(hours=3)).strftime(fmt)}",
            "LOCATION:Cafeteria",
            "END:VEVENT",
            "END:VCALENDAR",
            "",
        ]
    )


def _calendar_host(now: datetime, hits: list[str]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(str(request.url))
        if request.url.path.endswith("/basic.ics"):
            return httpx.Response(200, text=_ics(now), headers={"content-type": "text/calendar"})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


ICS_URL = "https://calendar.google.com/calendar/ical/team%40example.com/private-abc123/basic.ics"


async def test_calendar_ics_sync(client: httpx.AsyncClient, monkeypatch: Any) -> None:
    await _setup(client)
    now = datetime.now(UTC)
    hits: list[str] = []
    monkeypatch.setattr(calendar_fetch, "_transport", _calendar_host(now, hits))
    # Host resolution is skipped for the mock host (the guard itself is unit-tested).
    monkeypatch.setattr(get_settings(), "calendar_allow_private_urls", True)
    monkeypatch.setattr(get_settings(), "calendar_lookahead_h", 48)  # include tomorrow's sync

    bad = await client.post(
        "/api/v1/calendar/connections",
        json={"name": "Broken", "ics_url": "https://calendar.google.com/missing.ics"},
    )
    assert bad.status_code == 422 and "404" in bad.json()["error"]["message"]

    res = await client.post(
        "/api/v1/calendar/connections",
        json={"name": "Work", "ics_url": ICS_URL.replace("https://", "webcal://")},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["events_found"] == 4  # today's and tomorrow's daily sync, review, lunch
    assert body["with_meeting_link"] == 3
    assert body["connection"]["url_host"] == "calendar.google.com"
    assert hits[-1].startswith("https://calendar.google.com/")
    assert hits[-1].endswith("/private-abc123/basic.ics")

    async with get_session_factory()() as session:
        conn = await session.scalar(select(CalendarConnection))
        assert conn is not None and "private-abc123" not in conn.url_encrypted

    events = (await client.get("/api/v1/calendar/events")).json()
    by_title: dict[str, list[dict[str, Any]]] = {}
    for e in events:
        by_title.setdefault(e["title"], []).append(e)
    assert len(by_title["Daily sync"]) == 2
    daily = by_title["Daily sync"][0]
    assert daily["platform"] == "teams" and daily["status"] == "upcoming"
    assert daily["meeting_url"].startswith("https://teams.microsoft.com/l/meetup-join/19")
    assert by_title["Design review"][0]["platform"] == "meet"
    assert by_title["Design review"][0]["meeting_url"] == "https://meet.google.com/abc-defg-hij"
    assert by_title["Lunch"][0]["status"] == "no_link"

    # Re-sync is idempotent (no duplicate occurrences).
    conn_id = body["connection"]["id"]
    again = await client.post(f"/api/v1/calendar/connections/{conn_id}/sync")
    assert again.status_code == 200 and again.json()["events_found"] == 4
    assert len((await client.get("/api/v1/calendar/events")).json()) == len(events)

    patched = await client.patch(
        f"/api/v1/calendar/connections/{conn_id}", json={"auto_join": True}
    )
    assert patched.json()["auto_join"] is True
    # Explicit nulls on NOT NULL fields mean "unchanged" (used to be a 500).
    nulls = await client.patch(
        f"/api/v1/calendar/connections/{conn_id}", json={"name": None, "auto_join": None}
    )
    assert nulls.status_code == 200, nulls.text
    assert nulls.json()["name"] == "Work" and nulls.json()["auto_join"] is True
    removed = await client.delete(f"/api/v1/calendar/connections/{conn_id}")
    assert removed.status_code == 200
    async with get_session_factory()() as session:
        assert await session.scalar(select(func.count()).select_from(CalendarEvent)) == 0
    assert {"calendar.connected", "calendar.updated", "calendar.removed"} <= set(
        await _audit_actions()
    )


async def test_calendar_auto_join_schedules_one_bot_per_meeting(
    client: httpx.AsyncClient, monkeypatch: Any
) -> None:
    capture_service = pytest.importorskip("meetmind.capture.service")
    from meetmind.calendar.service import schedule_due_events

    admin = await _setup(client)
    now = datetime.now(UTC)
    monkeypatch.setattr(calendar_fetch, "_transport", _calendar_host(now, []))
    monkeypatch.setattr(get_settings(), "calendar_allow_private_urls", True)

    # Without capture configured, the real schedule_bot refuses with a clear message.
    res = await client.post(
        "/api/v1/calendar/connections",
        json={"name": "Admin cal", "ics_url": ICS_URL, "auto_join": True},
    )
    assert res.status_code == 201, res.text
    monkeypatch.setattr(get_settings(), "attendee_url", None)
    async with get_session_factory()() as session:
        handled = await schedule_due_events(session)
        await session.commit()
    assert handled == 1
    events = (await client.get("/api/v1/calendar/events")).json()
    due = next(e for e in events if e["title"] == "Daily sync" and e["status"] != "upcoming")
    assert due["status"] == "failed" and due["error"]
    async with get_session_factory()() as session:
        assert await session.scalar(select(func.count()).select_from(Meeting)) == 0

    # With capture available: stand in for Phase 5's schedule_bot and record the calls.
    calls: list[dict[str, Any]] = []

    async def fake_schedule_bot(
        session: Any,
        *,
        meeting: Meeting,
        meeting_url: str,
        join_at: datetime | None,
        created_by_user_id: str | None,
    ) -> Any:
        calls.append(
            {
                "meeting": meeting.id,
                "url": meeting_url,
                "join_at": join_at,
                "by": created_by_user_id,
                "title": meeting.title,
            }
        )
        return SimpleNamespace(id=new_id())

    monkeypatch.setattr(capture_service, "schedule_bot", fake_schedule_bot)
    async with get_session_factory()() as session:
        await session.execute(
            update(CalendarEvent)
            .values(status="upcoming", error=None)
            .where(CalendarEvent.status == "failed")
        )
        await session.commit()

    # A colleague has the same meeting in their own calendar.
    member_token = await _invite_member(client, "colleague@example.com")
    other = await client.post(
        "/api/v1/calendar/connections",
        json={"name": "Colleague", "ics_url": ICS_URL, "auto_join": True},
        headers={"Authorization": f"Bearer {member_token}"},
    )
    assert other.status_code == 201, other.text

    async with get_session_factory()() as session:
        handled = await schedule_due_events(session)
        await session.commit()
    assert handled == 2  # both calendars' copies of the meeting starting in a minute
    assert len(calls) == 1  # but only one bot
    call = calls[0]
    assert call["title"] == "Daily sync" and call["url"].startswith("https://teams.microsoft.com")
    assert call["by"] == admin["user"]["id"]
    assert call["join_at"] is not None and call["join_at"] > now
    async with get_session_factory()() as session:
        scheduled = (
            await session.scalars(select(CalendarEvent).where(CalendarEvent.status == "scheduled"))
        ).all()
        assert len(scheduled) == 2 and len({e.bot_session_id for e in scheduled}) == 1
        meeting = await session.get(Meeting, call["meeting"])
        assert meeting is not None and meeting.status == MeetingStatus.scheduled
        assert meeting.platform == "teams" and meeting.source == "bot"

    # Nothing new on the next tick (once per URL + start time).
    async with get_session_factory()() as session:
        assert await schedule_due_events(session) == 0
    assert len(calls) == 1

    # "Send notetaker" for a later event works on demand.
    events = (await client.get("/api/v1/calendar/events")).json()
    review = next(e for e in events if e["title"] == "Design review")
    sent = await client.post(f"/api/v1/calendar/events/{review['id']}/notetaker")
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "scheduled" and len(calls) == 2
    lunch = next(e for e in events if e["title"] == "Lunch")
    no_link = await client.post(f"/api/v1/calendar/events/{lunch['id']}/notetaker")
    assert no_link.status_code == 422
    assert "calendar.bot_scheduled" in await _audit_actions()


async def test_calendar_auto_join_skips_inactive_users_and_survives_errors(
    client: httpx.AsyncClient, monkeypatch: Any
) -> None:
    capture_service = pytest.importorskip("meetmind.capture.service")
    from meetmind.calendar.service import schedule_due_events

    admin = await _setup(client)
    now = datetime.now(UTC)
    monkeypatch.setattr(calendar_fetch, "_transport", _calendar_host(now, []))
    monkeypatch.setattr(get_settings(), "calendar_allow_private_urls", True)
    res = await client.post(
        "/api/v1/calendar/connections",
        json={"name": "Cal", "ics_url": ICS_URL, "auto_join": True},
    )
    assert res.status_code == 201, res.text

    # A deactivated user's calendar sends no bot.
    async with get_session_factory()() as session:
        await session.execute(
            update(User).where(User.id == admin["user"]["id"]).values(is_active=False)
        )
        await session.commit()
    async with get_session_factory()() as session:
        assert await schedule_due_events(session) == 0
    async with get_session_factory()() as session:
        await session.execute(
            update(User).where(User.id == admin["user"]["id"]).values(is_active=True)
        )
        await session.commit()

    # An unexpected error in the capture module fails that event only (no exception escapes,
    # the half-created meeting is rolled back, the tick still commits).
    async def broken_schedule_bot(session: Any, **_: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(capture_service, "schedule_bot", broken_schedule_bot)
    async with get_session_factory()() as session:
        assert await schedule_due_events(session) == 1
        await session.commit()
    async with get_session_factory()() as session:
        failed = (
            await session.scalars(select(CalendarEvent).where(CalendarEvent.status == "failed"))
        ).all()
        assert len(failed) == 1 and failed[0].error and "boom" not in failed[0].error
        assert await session.scalar(select(func.count()).select_from(Meeting)) == 0
