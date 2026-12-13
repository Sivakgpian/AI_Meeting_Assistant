"""Phase 5 capture end to end against a stand-in Attendee server (httpx.MockTransport injected
through `set_transport_factory`; the product code is the real HTTP client):

* send a bot through the API, duplicate-link protection, configuration errors,
* signed webhooks (valid, invalid, missing, replayed), participant and speech events,
* bot ends -> the recording (tests/fixtures/librispeech_1.flac bytes) is downloaded from the
  presigned URL into storage as the meeting's original recording and a processing job is queued,
* polling fallback (`sync_active_bots`) including leave, scheduled bots, and "no recording",
* browser recorder upload path: a MediaRecorder-like WebM/Opus file (no duration header).
"""

from __future__ import annotations

import base64
import json
import secrets
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import select

from meetmind.audio import ffmpeg
from meetmind.capture import attendee as attendee_module
from meetmind.capture.hints import speech_hints
from meetmind.capture.service import sync_active_bots
from meetmind.capture.signatures import SIGNATURE_HEADER, sign_payload
from meetmind.core import settings as settings_module
from meetmind.db.base import utcnow
from meetmind.db.models import (
    AuditLog,
    BotSession,
    CaptureEvent,
    Job,
    JobStatus,
    Recording,
    RecordingKind,
)
from meetmind.db.session import get_session_factory
from meetmind.storage import get_storage

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("truncate_db")]

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "librispeech_1.flac"
SECRET = base64.b64encode(secrets.token_bytes(32)).decode()
API_KEY = "test-api-key"
ATTENDEE_URL = "http://attendee.internal:8000"
WEBHOOK_URL = "https://meetmind.test/api/v1/capture/attendee/webhook"
STORAGE_HOST = "storage.attendee.test"
START_MS = 1_765_000_000_000
ADMIN = {
    "org_name": "FlowIQ",
    "email": "admin@example.com",
    "name": "Admin",
    "password": "AdminPassw0rd!",
}


class FakeAttendee:
    """Implements the Attendee endpoints MeetMind uses, with the documented payload shapes."""

    def __init__(self) -> None:
        self.bots: dict[str, dict[str, Any]] = {}
        self.created: list[dict[str, Any]] = []
        self.calls: list[tuple[str, str]] = []
        self.downloads = 0
        self.deleted_data: list[str] = []
        # Simulates a lost create response: the bot is created, but the client sees a 504.
        self.lose_create_response = False

    def bot(self, bot_id: str, state: str, sub_type: str | None = None) -> None:
        self.bots[bot_id]["state"] = state
        self.bots[bot_id]["events"].append(
            {"type": "state", "sub_type": sub_type, "created_at": "2026-12-13T10:00:00Z"}
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.path))
        if request.url.host == STORAGE_HOST:
            assert "authorization" not in request.headers  # API key never leaves for storage
            assert "X-Amz-Signature" in str(request.url)
            self.downloads += 1
            return httpx.Response(200, content=FIXTURE.read_bytes())
        assert request.headers.get("authorization") == f"Token {API_KEY}"
        parts = [p for p in request.url.path.split("/") if p]  # api, v1, bots, id, action
        assert parts[:3] == ["api", "v1", "bots"], request.url.path
        if request.method == "POST" and len(parts) == 3:
            body = json.loads(request.content)
            self.created.append(body)
            bot_id = f"bot_{len(self.created)}"
            state = "scheduled" if body.get("join_at") else "joining"
            self.bots[bot_id] = {"id": bot_id, "state": state, "events": [], "recording": True}
            if self.lose_create_response:
                return httpx.Response(504, text="gateway timeout")
            return httpx.Response(201, json=self._bot(bot_id))
        bot_id = parts[3]
        if bot_id not in self.bots:
            return httpx.Response(404, json={"error": "Bot not found"})
        action = parts[4] if len(parts) > 4 else None
        bot = self.bots[bot_id]
        if action is None and request.method == "GET":
            return httpx.Response(200, json=self._bot(bot_id))
        if action is None and request.method == "DELETE":
            del self.bots[bot_id]
            return httpx.Response(200, json={})
        if action == "leave":
            bot["state"] = "leaving"
            return httpx.Response(200, json=self._bot(bot_id))
        if action == "recording":
            if bot["state"] != "ended" or not bot["recording"]:
                return httpx.Response(404, json={"error": "No recording found for bot"})
            url = f"https://{STORAGE_HOST}/recordings/{bot_id}.flac?X-Amz-Signature=abc123"
            return httpx.Response(200, json={"url": url, "start_timestamp_ms": START_MS})
        if action == "participants":
            cursor = parse_qs(request.url.query.decode()).get("cursor", [None])[0]
            if cursor is None:
                return httpx.Response(
                    200,
                    json={
                        "next": f"http://elsewhere/api/v1/bots/{bot_id}/participants?cursor=p2",
                        "previous": None,
                        "results": [
                            {
                                "id": "par_1",
                                "name": "Alice Example",
                                "uuid": "u-alice",
                                "user_uuid": None,
                                "is_host": True,
                            },
                        ],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "next": None,
                    "previous": None,
                    "results": [
                        {
                            "id": "par_2",
                            "name": "Bob Example",
                            "uuid": "u-bob",
                            "user_uuid": "zoom-77",
                            "is_host": False,
                        },
                    ],
                },
            )
        if action == "participant_events":
            return httpx.Response(
                200,
                json={
                    "next": None,
                    "previous": None,
                    "results": [
                        _pevent("pe_b1", "Bob Example", "u-bob", "speech_start", START_MS + 6000),
                        _pevent("pe_b2", "Bob Example", "u-bob", "speech_stop", START_MS + 9000),
                    ],
                },
            )
        if action == "delete_data":
            self.deleted_data.append(bot_id)
            bot["state"] = "data_deleted"
            return httpx.Response(200, json=self._bot(bot_id))
        return httpx.Response(404, json={"error": "unknown route"})

    def _bot(self, bot_id: str) -> dict[str, Any]:
        bot = self.bots[bot_id]
        return {
            "id": bot_id,
            "metadata": {},
            "meeting_url": "https://meet.google.com/abc-defg-hij",
            "state": bot["state"],
            "events": bot["events"],
            "transcription_state": "not_started",
            "recording_state": "in_progress",
            "join_at": None,
            "deduplication_key": None,
        }


def _pevent(eid: str, name: str, uuid_: str, event_type: str, ts: int) -> dict[str, Any]:
    return {
        "id": eid,
        "participant_name": name,
        "participant_uuid": uuid_,
        "participant_user_uuid": None,
        "participant_is_host": False,
        "event_type": event_type,
        "event_data": {},
        "timestamp_ms": ts,
    }


def _webhook(bot_id: str, trigger: str, data: dict[str, Any], key: str | None = None) -> dict:
    return {
        "idempotency_key": key or str(uuid.uuid4()),
        "bot_id": bot_id,
        "bot_metadata": {},
        "trigger": trigger,
        "data": data,
    }


def _state(new: str, old: str, event_type: str = "x", sub: str | None = None) -> dict:
    return {
        "new_state": new,
        "old_state": old,
        "created_at": "2026-12-13T10:00:00Z",
        "event_type": event_type,
        "event_sub_type": sub,
        "event_metadata": {},
    }


async def _post_webhook(
    client: httpx.AsyncClient, payload: dict, *, signature: str | None = "valid"
) -> httpx.Response:
    headers = {"Content-Type": "application/json", "User-Agent": "Attendee-Webhook/1.0"}
    if signature == "valid":
        headers[SIGNATURE_HEADER] = sign_payload(payload, SECRET)
    elif signature is not None:
        headers[SIGNATURE_HEADER] = signature
    # requests(json=...) formatting, as Attendee sends it
    return await client.post(
        "/api/v1/capture/attendee/webhook", content=json.dumps(payload), headers=headers
    )


def _set_env(monkeypatch: pytest.MonkeyPatch, **values: str) -> None:
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    settings_module.get_settings.cache_clear()


@pytest.fixture
def fake_attendee(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeAttendee]:
    fake = FakeAttendee()
    _set_env(
        monkeypatch,
        MM_ATTENDEE_URL=ATTENDEE_URL,
        MM_ATTENDEE_API_KEY=API_KEY,
        MM_ATTENDEE_WEBHOOK_SECRET=SECRET,
        MM_ATTENDEE_WEBHOOK_URL=WEBHOOK_URL,
        MM_ATTENDEE_DOWNLOAD_BASE_URL="",
        MM_ATTENDEE_DELETE_AFTER_FETCH="true",
    )
    attendee_module.set_transport_factory(lambda: httpx.MockTransport(fake.handler))
    yield fake
    attendee_module.set_transport_factory(None)
    monkeypatch.undo()
    settings_module.get_settings.cache_clear()


async def _login(client: httpx.AsyncClient) -> dict[str, Any]:
    res = await client.post("/api/v1/auth/setup", json=ADMIN)
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['access_token']}"
    return res.json()["user"]


async def test_bot_via_api_webhooks_and_recording_fetch(
    client: httpx.AsyncClient, fake_attendee: FakeAttendee
) -> None:
    me = await _login(client)

    status = (await client.get("/api/v1/capture/status")).json()
    assert status["configured"] is True and status["webhook_configured"] is True
    assert status["bot_display_name"]

    bad = await client.post("/api/v1/capture/bots", json={"meeting_url": "https://example.com/x"})
    assert bad.status_code == 422
    assert "Google Meet, Microsoft Teams or Zoom" in bad.json()["error"]["message"]

    res = await client.post(
        "/api/v1/capture/bots",
        json={
            "meeting_url": "Join: https://meet.google.com/abc-defg-hij?authuser=0",
            "title": "Weekly sync",
        },
    )
    assert res.status_code == 201, res.text
    bot = res.json()
    assert bot["status"] == "joining" and bot["external_id"] == "bot_1"
    assert bot["platform"] == "meet"
    assert bot["normalized_url"] == "https://meet.google.com/abc-defg-hij"
    assert bot["meeting"]["status"] == "capturing" and bot["meeting"]["title"] == "Weekly sync"
    meeting_id = bot["meeting_id"]

    created = fake_attendee.created[0]
    assert created["meeting_url"] == "https://meet.google.com/abc-defg-hij"
    assert created["recording_settings"]["format"] == "mp3"
    assert created["recording_settings"]["record_participant_speech_start_stop_events"] is True
    assert created["transcription_settings"] == {"enabled": False}
    assert created["deduplication_key"] == f"meetmind-{bot['id']}"
    assert created["webhooks"][0]["url"] == WEBHOOK_URL
    assert "participant_events.speech_start_stop" in created["webhooks"][0]["triggers"]
    assert all(isinstance(v, str) for v in created["metadata"].values())
    assert "join_at" not in created

    dup = await client.post(
        "/api/v1/capture/bots", json={"meeting_url": "HTTPS://MEET.GOOGLE.COM/ABC-DEFG-HIJ"}
    )
    assert dup.status_code == 409 and dup.json()["error"]["details"]["bot_id"] == bot["id"]

    listed = (await client.get("/api/v1/capture/bots?active=true")).json()["items"]
    assert [b["id"] for b in listed] == [bot["id"]]

    # Signatures: missing, wrong, tampered -> 401 and nothing recorded.
    joined = _webhook("bot_1", "bot.state_change", _state("joined_recording", "joining"))
    assert (await _post_webhook(client, joined, signature=None)).status_code == 401
    assert (await _post_webhook(client, joined, signature="AAAA")).status_code == 401
    forged = {**joined, "bot_id": "bot_1", "trigger": "bot.state_change"}
    good_sig = sign_payload(joined, SECRET)
    forged["data"] = _state("ended", "joined_recording")
    assert (await _post_webhook(client, forged, signature=good_sig)).status_code == 401

    ok = await _post_webhook(client, joined)
    assert ok.status_code == 200 and ok.json() == {"ok": True, "duplicate": False}
    replay = await _post_webhook(client, joined)
    assert replay.status_code == 200 and replay.json()["duplicate"] is True
    current = (await client.get(f"/api/v1/capture/bots/{bot['id']}")).json()
    assert current["status"] == "recording" and current["provider_state"] == "joined_recording"

    # Participants and speech events (webhooks), recorded before the recording exists.
    for payload in (
        _webhook(
            "bot_1",
            "participant_events.join_leave",
            _pevent("pe_a0", "Alice Example", "u-alice", "join", START_MS - 5000),
        ),
        _webhook(
            "bot_1",
            "participant_events.speech_start_stop",
            _pevent("pe_a1", "Alice Example", "u-alice", "speech_start", START_MS + 1000),
        ),
        _webhook(
            "bot_1",
            "participant_events.speech_start_stop",
            _pevent("pe_a2", "Alice Example", "u-alice", "speech_stop", START_MS + 4500),
        ),
    ):
        assert (await _post_webhook(client, payload)).status_code == 200

    # The bot ends: the webhook schedules the fetch, which runs as a background task.
    fake_attendee.bot("bot_1", "ended")
    ended = _webhook(
        "bot_1", "bot.state_change", _state("ended", "post_processing", "post_processing_completed")
    )
    assert (await _post_webhook(client, ended)).status_code == 200
    assert fake_attendee.downloads == 1
    assert fake_attendee.deleted_data == ["bot_1"]

    done = (await client.get(f"/api/v1/capture/bots/{bot['id']}")).json()
    assert done["status"] == "completed" and done["is_active"] is False
    assert done["recording_fetched_at"] is not None and done["error"] is None
    names = sorted(p["display_name"] for p in done["participants"])
    assert names == ["Alice Example", "Bob Example"]  # webhook + paginated backfill
    alice = next(p for p in done["participants"] if p["display_name"] == "Alice Example")
    assert alice["is_host"] is True and alice["speech_events"] == 1 and alice["joined_at"]

    detail = (await client.get(f"/api/v1/meetings/{meeting_id}")).json()
    assert detail["source"] == "bot" and detail["platform"] == "meet"
    assert detail["status"] == "processing"
    assert detail["latest_job"]["status"] == "queued"
    assert detail["consent_notice"] and status["bot_display_name"] in detail["consent_notice"]
    originals = [r for r in detail["recordings"] if r["kind"] == "original"]
    assert len(originals) == 1 and originals[0]["size_bytes"] == FIXTURE.stat().st_size
    assert originals[0]["original_filename"] == "attendee-bot_1.flac"

    async with get_session_factory()() as session:
        rec = await session.scalar(
            select(Recording).where(
                Recording.meeting_id == meeting_id, Recording.kind == RecordingKind.original
            )
        )
        assert rec is not None
        assert get_storage().get_bytes(rec.storage_key) == FIXTURE.read_bytes()
        job = await session.scalar(select(Job).where(Job.meeting_id == meeting_id))
        assert (
            job is not None
            and job.status == JobStatus.queued
            and job.created_by_user_id == me["id"]
        )
        hints = await speech_hints(session, meeting_id)
        assert [(h.name, h.start_s, h.end_s) for h in hints] == [
            ("Alice Example", 1.0, 4.5),
            ("Bob Example", 6.0, 9.0),
        ]
        actions = set(
            (
                await session.scalars(
                    select(AuditLog.action).where(AuditLog.target_id == meeting_id)
                )
            ).all()
        )
        assert {"capture.bot_created", "capture.recording_stored"} <= actions
        events = (await session.scalars(select(CaptureEvent.event_type))).all()
        assert events.count("bot.state_change") == 2  # replay was not stored twice

    # A late duplicate "ended" delivery does nothing.
    again = _webhook("bot_1", "bot.state_change", _state("ended", "post_processing"))
    assert (await _post_webhook(client, again)).status_code == 200
    assert fake_attendee.downloads == 1

    # The same link can get a new bot once the first one is finished.
    second = await client.post(
        "/api/v1/capture/bots", json={"meeting_url": "https://meet.google.com/abc-defg-hij"}
    )
    assert second.status_code == 201


async def test_polling_fallback_leave_scheduled_and_no_recording(
    client: httpx.AsyncClient, fake_attendee: FakeAttendee
) -> None:
    await _login(client)
    zoom = await client.post(
        "/api/v1/capture/bots",
        json={"meeting_url": "https://acme.zoom.us/j/84315220467?pwd=abc&from=addon"},
    )
    assert zoom.status_code == 201, zoom.text
    zoom_bot = zoom.json()
    assert zoom_bot["normalized_url"] == "https://zoom.us/j/84315220467?pwd=abc"

    # No webhooks at all: the sync loop follows the state.
    fake_attendee.bot("bot_1", "joined_recording")
    result = await sync_active_bots()
    assert result.checked == 1 and result.fetched == 0 and not result.errors
    assert (await client.get(f"/api/v1/capture/bots/{zoom_bot['id']}")).json()[
        "status"
    ] == "recording"

    left = await client.post(f"/api/v1/capture/bots/{zoom_bot['id']}/leave")
    assert left.status_code == 200 and left.json()["status"] == "leaving"
    assert ("POST", "/api/v1/bots/bot_1/leave") in fake_attendee.calls
    again = await client.post(f"/api/v1/capture/bots/{zoom_bot['id']}/leave")
    assert again.status_code == 409

    fake_attendee.bot("bot_1", "ended")
    result = await sync_active_bots()
    assert result.fetched == 1
    detail = (await client.get(f"/api/v1/meetings/{zoom_bot['meeting_id']}")).json()
    assert detail["latest_job"]["status"] == "queued"
    assert any(r["kind"] == "original" for r in detail["recordings"])

    # A bot for later is only recorded; cancelling it never touches Attendee.
    later = (utcnow() + timedelta(hours=2)).isoformat()
    scheduled = await client.post(
        "/api/v1/capture/bots",
        json={"meeting_url": "https://teams.live.com/meet/9876543210123?p=AbC", "join_at": later},
    )
    assert scheduled.status_code == 201
    sched = scheduled.json()
    assert sched["status"] == "scheduled" and sched["external_id"] is None
    assert sched["meeting"]["status"] == "scheduled"
    assert len(fake_attendee.created) == 1
    cancelled = await client.post(f"/api/v1/capture/bots/{sched['id']}/leave")
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"

    # A bot that ends without a recording fails with the platform's reason after the wait.
    nope = await client.post(
        "/api/v1/capture/bots", json={"meeting_url": "https://meet.google.com/zzz-yyyy-xxx"}
    )
    assert nope.status_code == 201
    nope_bot = nope.json()
    fake_attendee.bots["bot_2"]["recording"] = False
    fake_attendee.bot("bot_2", "ended", sub_type="meeting_not_found")
    t0 = utcnow()
    first = await sync_active_bots(now=t0)
    assert first.fetched == 0
    assert (await client.get(f"/api/v1/capture/bots/{nope_bot['id']}")).json()["status"] == "ended"
    await sync_active_bots(now=t0 + timedelta(minutes=11))
    failed = (await client.get(f"/api/v1/capture/bots/{nope_bot['id']}")).json()
    assert failed["status"] == "failed" and failed["error"] == "The meeting link does not exist"
    assert failed["meeting"]["status"] == "failed"

    # A scheduled bot is created at Attendee by the sync loop once its join time is near.
    soon = await client.post(
        "/api/v1/capture/bots",
        json={"meeting_url": "https://zoom.us/j/111222333", "join_at": later},
    )
    soon_bot = soon.json()
    assert soon_bot["external_id"] is None
    await sync_active_bots(now=utcnow() + timedelta(hours=1, minutes=50))
    async with get_session_factory()() as session:
        row = await session.get(BotSession, soon_bot["id"])
        assert row is not None and row.external_id == "bot_3" and row.status == "scheduled"
    assert fake_attendee.created[-1]["join_at"].endswith("Z")


async def test_webhook_adopts_bot_after_lost_create_response(
    client: httpx.AsyncClient, fake_attendee: FakeAttendee
) -> None:
    await _login(client)
    fake_attendee.lose_create_response = True
    res = await client.post(
        "/api/v1/capture/bots", json={"meeting_url": "https://meet.google.com/abc-defg-hij"}
    )
    assert res.status_code == 201, res.text
    bot = res.json()
    # Attendee was unreachable from MeetMind's point of view: kept, retried by the sync loop.
    assert bot["external_id"] is None and bot["status"] == "scheduled"
    assert bot["error"] and "retrying" in bot["error"]
    created = fake_attendee.created[0]
    assert created["metadata"]["meetmind_bot_session_id"] == bot["id"]

    # The signed webhook names the MeetMind session in bot_metadata: the bot id is adopted.
    payload = _webhook("bot_1", "bot.state_change", _state("joined_recording", "joining"))
    payload["bot_metadata"] = created["metadata"]
    assert (await _post_webhook(client, payload)).status_code == 200
    current = (await client.get(f"/api/v1/capture/bots/{bot['id']}")).json()
    assert current["external_id"] == "bot_1" and current["status"] == "recording"
    assert current["error"] is None

    # A forged session id (another, finished or unknown bot) is never adopted.
    stranger = _webhook("bot_99", "bot.state_change", _state("ended", "joined_recording"))
    stranger["bot_metadata"] = {"meetmind_bot_session_id": bot["id"]}
    assert (await _post_webhook(client, stranger)).status_code == 200
    current = (await client.get(f"/api/v1/capture/bots/{bot['id']}")).json()
    assert current["external_id"] == "bot_1" and current["status"] == "recording"


async def test_not_configured(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, MM_ATTENDEE_URL="", MM_ATTENDEE_API_KEY="", MM_ATTENDEE_WEBHOOK_SECRET="")
    try:
        await _login(client)
        status = (await client.get("/api/v1/capture/status")).json()
        assert status["configured"] is False and "MM_ATTENDEE_URL" in status["reason"]
        assert status["webhook_configured"] is False
        res = await client.post(
            "/api/v1/capture/bots", json={"meeting_url": "https://meet.google.com/abc-defg-hij"}
        )
        assert res.status_code == 422
        assert "not configured" in res.json()["error"]["message"]
        hook = await client.post("/api/v1/capture/attendee/webhook", content=b"{}")
        assert hook.status_code == 503
    finally:
        monkeypatch.undo()
        settings_module.get_settings.cache_clear()


async def test_browser_recorder_upload_path(client: httpx.AsyncClient, tmp_path: Path) -> None:
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    webm = tmp_path / "recording.webm"
    # Written to a pipe like MediaRecorder: the muxer cannot seek back, so there is no duration
    # in the header (the case ffmpeg.probe must handle).
    with webm.open("wb") as fh:
        proc = subprocess.run(  # noqa: S603
            [
                shutil.which("ffmpeg") or "ffmpeg",
                "-v",
                "error",
                "-i",
                str(FIXTURE),
                "-c:a",
                "libopus",
                "-b:a",
                "32k",
                "-f",
                "webm",
                "pipe:1",
            ],
            stdout=fh,
            stderr=subprocess.PIPE,
            check=False,
        )
    if proc.returncode != 0:
        pytest.skip(f"ffmpeg cannot encode WebM/Opus here: {proc.stderr.decode()[-200:]}")
    info = ffmpeg.probe(webm)
    reference = ffmpeg.probe(FIXTURE).duration_s
    assert info.codec == "opus" and abs(info.duration_s - reference) < 0.5

    await _login(client)
    consent = "Everyone in this meeting knows it is being recorded"
    missing = await client.post(
        "/api/v1/uploads",
        files={"file": ("recording.webm", webm.read_bytes(), "audio/webm;codecs=opus")},
        data={"title": "Hallway chat", "source": "browser"},
    )
    assert missing.status_code == 422
    res = await client.post(
        "/api/v1/uploads",
        files={"file": ("recording.webm", webm.read_bytes(), "audio/webm;codecs=opus")},
        data={
            "title": "Hallway chat",
            "source": "browser",
            "consent_notice": consent,
            "platform": "in_person",
        },
    )
    assert res.status_code == 201, res.text
    meeting = res.json()["meeting"]
    assert meeting["source"] == "browser" and res.json()["job"]["status"] == "queued"
    detail = (await client.get(f"/api/v1/meetings/{meeting['id']}")).json()
    assert detail["consent_notice"] == consent
    assert detail["recordings"][0]["mime"] == "audio/webm;codecs=opus"
