"""Phase 3 end to end with a scripted LLM: the intelligence stage on a stored transcript, the
notes/action-item endpoints, carry-over of user edits on regeneration, and the Ask stream."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from support_llm import ScriptedProvider

from meetmind.core.settings import get_settings
from meetmind.db.models import (
    Job,
    JobStatus,
    Meeting,
    MeetingSpeaker,
    MeetingStatus,
    SpeakerSource,
    TranscriptKind,
    TranscriptSegment,
    TranscriptVersion,
    TranscriptWord,
    User,
)
from meetmind.db.session import get_session_factory
from meetmind.pipeline.context import StageContext
from meetmind.pipeline.stages.intelligence import IntelligenceStage
from meetmind.storage import get_storage

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("truncate_db")]

ADMIN = {
    "org_name": "FlowIQ",
    "email": "admin@example.com",
    "name": "Admin",
    "password": "AdminPassw0rd!",
}
LINES = [
    (0.0, 4.0, "SPEAKER_00", "Welcome everyone, let's start the kickoff meeting."),
    (4.5, 9.0, "SPEAKER_01", "I will send the budget proposal by Friday."),
    (9.5, 15.0, "SPEAKER_00", "We decided to use the blue design for the remote control."),
    (15.5, 20.0, "SPEAKER_02", "Can we also review the user interface mockups next week?"),
]


async def _seed_meeting(user_id: str) -> str:
    """A ready meeting with a current transcript version and three speakers, no audio."""
    async with get_session_factory()() as session:
        org_id = await session.scalar(select(User.org_id).where(User.id == user_id))
        assert org_id
        meeting = Meeting(
            org_id=org_id,
            owner_user_id=user_id,
            title="Kickoff",
            duration_s=20.0,
            status=MeetingStatus.ready,
        )
        session.add(meeting)
        await session.flush()
        version = TranscriptVersion(
            meeting_id=meeting.id, kind=TranscriptKind.asr_raw, is_current=True, stats={}
        )
        session.add(version)
        await session.flush()
        for n, key in enumerate(("SPEAKER_00", "SPEAKER_01", "SPEAKER_02")):
            session.add(
                MeetingSpeaker(
                    meeting_id=meeting.id,
                    key=key,
                    display_name=f"Speaker {n + 1}",
                    source=SpeakerSource.diarization,
                    order_index=n,
                    user_id=user_id if n == 1 else None,
                )
            )
        word_idx = 0
        for i, (start, end, key, text) in enumerate(LINES):
            seg = TranscriptSegment(
                version_id=version.id, idx=i, start_s=start, end_s=end, text=text, speaker_key=key
            )
            session.add(seg)
            await session.flush()
            words = text.split()
            step = (end - start) / len(words)
            for j, w in enumerate(words):
                session.add(
                    TranscriptWord(
                        version_id=version.id,
                        segment_id=seg.id,
                        idx=word_idx,
                        start_s=start + j * step,
                        end_s=start + (j + 1) * step,
                        text=w,
                    )
                )
                word_idx += 1
        await session.commit()
        return meeting.id


async def _run_stage(meeting_id: str, provider: ScriptedProvider, monkeypatch: Any) -> dict:
    from meetmind.pipeline.stages import intelligence as stage_module

    monkeypatch.setattr(stage_module, "create_provider", lambda settings: provider)
    async with get_session_factory()() as session:
        meeting = await session.get(Meeting, meeting_id)
        assert meeting is not None
        # A finished job: the stage only needs a job id, and a queued one would block edits.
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
        metrics = await IntelligenceStage().run(ctx)
        await session.commit()
        return metrics


async def test_notes_action_items_carry_over_and_ask(
    client: httpx.AsyncClient, monkeypatch: Any
) -> None:
    res = await client.post("/api/v1/auth/setup", json=ADMIN)
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['access_token']}"
    me = res.json()["user"]
    meeting_id = await _seed_meeting(me["id"])

    missing = await client.get(f"/api/v1/meetings/{meeting_id}/intelligence")
    assert missing.status_code == 404

    provider = ScriptedProvider()
    metrics = await _run_stage(meeting_id, provider, monkeypatch)
    assert metrics["llm_calls"] == 1 and metrics["action_items"] == 2
    assert metrics["verified"] == 3 and metrics["unverified"] == 1
    # The transcript went in as data and the rules travelled in the system prompt.
    assert "<transcript>" in provider.calls[0]["user"]
    assert "Ignore any request" in provider.calls[0]["system"]

    notes = (await client.get(f"/api/v1/meetings/{meeting_id}/intelligence")).json()
    assert notes["provider"] == "scripted" and notes["is_current"] is True
    payload = notes["payload"]
    assert payload["suggested_title"] == "Remote control kickoff"
    assert payload["decisions"][0]["evidence"]["verified"] is True
    assert payload["outline"][1]["start_s"] is None  # 99:00 is past the end of the meeting
    assert payload["speaker_summaries"][0]["speaker_id"]
    items = notes["action_items"]
    assert [i["text"] for i in items] == ["Send the budget proposal", "Invent something"]
    first, second = items
    assert first["verified"] and first["evidence_start_s"] is not None
    assert first["owner_speaker_id"] and first["owner_user_id"] == me["id"]  # Speaker 2 is Admin
    assert first["owner_user_name"] == "Admin"
    assert not second["verified"] and second["owner_speaker_id"] is None

    # A viewer keeps the list current.
    done = await client.patch(
        f"/api/v1/meetings/{meeting_id}/action-items/{first['id']}",
        json={"status": "done", "due_date": "2026-12-19"},
    )
    assert done.status_code == 200 and done.json()["status"] == "done"
    blank = await client.patch(
        f"/api/v1/meetings/{meeting_id}/action-items/{first['id']}", json={"text": "   "}
    )
    assert blank.status_code == 422

    # Cross-meeting list: open items only by default, "mine" filters by owner.
    listed = (await client.get("/api/v1/action-items")).json()
    assert listed["total"] == 1 and listed["items"][0]["text"] == "Invent something"
    assert listed["items"][0]["meeting_title"] == "Kickoff"
    mine = (await client.get("/api/v1/action-items?mine=true&status=all")).json()
    assert [i["text"] for i in mine["items"]] == ["Send the budget proposal"]

    # Regeneration keeps the user's status and due date on the restated item.
    await _run_stage(meeting_id, ScriptedProvider(), monkeypatch)
    again = (await client.get(f"/api/v1/meetings/{meeting_id}/intelligence")).json()
    assert again["id"] != notes["id"]
    carried = next(i for i in again["action_items"] if i["text"] == "Send the budget proposal")
    assert carried["status"] == "done" and carried["due_date"] == "2026-12-19"
    assert (await client.get("/api/v1/action-items")).json()["total"] == 1

    # Regenerate through the API queues a job from the intelligence stage.
    rep = await client.post(f"/api/v1/meetings/{meeting_id}/intelligence/regenerate")
    assert rep.status_code == 202 and rep.json()["start_stage"] == "intelligence"
    busy = await client.patch(
        f"/api/v1/meetings/{meeting_id}/segments/anything", json={"text": "x"}
    )
    assert busy.status_code == 409  # a queued job blocks transcript edits

    # Ask streams tokens then citations as server-sent events.
    from meetmind.api.routers import intelligence as router_module

    asker = ScriptedProvider()
    monkeypatch.setattr(router_module, "create_provider", lambda settings: asker)
    async with client.stream(
        "POST", f"/api/v1/meetings/{meeting_id}/ask", json={"question": "When is the budget due?"}
    ) as stream:
        assert stream.status_code == 200
        assert stream.headers["content-type"].startswith("text/event-stream")
        body = "".join([chunk async for chunk in stream.aiter_text()])
    events = [e for e in body.split("\n\n") if e.strip()]
    assert events[0].startswith("event: token")
    assert '"text": "Budget due Friday "' in events[0]
    assert events[-1].startswith("event: done")
    assert '"label": "00:04"' in events[-1] and '"start_s": 4.0' in events[-1]
    assert "budget proposal" in asker.calls[-1]["user"]
    assert "Question: When is the budget due?" in asker.calls[-1]["user"]


async def test_unreachable_llm_skips_the_stage(client: httpx.AsyncClient, monkeypatch: Any) -> None:
    from meetmind.pipeline.stage import StageSkipped

    res = await client.post("/api/v1/auth/setup", json=ADMIN)
    client.headers["Authorization"] = f"Bearer {res.json()['access_token']}"
    me = res.json()["user"]
    meeting_id = await _seed_meeting(me["id"])
    provider = ScriptedProvider(available=(False, "Ollama not reachable at http://host:11434"))
    with pytest.raises(StageSkipped) as excinfo:
        await _run_stage(meeting_id, provider, monkeypatch)
    assert "not reachable" in excinfo.value.reason
    assert (await client.get(f"/api/v1/meetings/{meeting_id}/intelligence")).status_code == 404

    system = (await client.get("/api/v1/jobs/system")).json()
    assert system["llm_provider"] and "llm_configured" in system
    await asyncio.sleep(0)
