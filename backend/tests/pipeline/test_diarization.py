"""End-to-end diarization on a real four-speaker meeting excerpt (AMI ES2002a, 76.5-136.5 s,
CC BY 4.0). Needs ffmpeg, the Parakeet model, pyannote weights, and a valid HF_TOKEN; skipped
otherwise. On CPU the diarization of this 60 s clip takes a few minutes."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest

from meetmind.core.settings import get_settings

pytestmark = [pytest.mark.integration, pytest.mark.models, pytest.mark.usefixtures("truncate_db")]

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "ami_es2002a_4spk_60s.flac"
ADMIN = {
    "org_name": "FlowIQ",
    "email": "admin@example.com",
    "name": "Admin",
    "password": "AdminPassw0rd!",
}
# Clip-relative times (from the AMI reference): the marketing expert introduces himself at
# 5.5-8.0 s; the project manager holds the floor from 16.1 s to 25.3 s. On this short clip
# pyannote merges some of the four voices (2-3 clusters); these two are always kept apart
# (the full 8-minute meeting yields all four, see docs/DEVELOPMENT_PLAN.md).
T_MARKETING = 7.0
T_MANAGER = 20.0


def _segment_at(segments: list[dict[str, Any]], t: float) -> dict[str, Any]:
    """The segment containing `t`, else the one whose midpoint is nearest."""
    for seg in segments:
        if seg["start_s"] <= t <= seg["end_s"]:
            return seg
    return min(segments, key=lambda s: abs((s["start_s"] + s["end_s"]) / 2 - t))


async def _run_worker_once() -> None:
    from meetmind.worker.main import worker_loop

    assert await worker_loop(asyncio.Event(), once=True) == 1


@pytest.mark.skipif(not get_settings().hf_token, reason="HF_TOKEN not configured")
async def test_speakers_are_separated_and_manageable(client: httpx.AsyncClient) -> None:
    res = await client.post("/api/v1/auth/setup", json=ADMIN)
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['access_token']}"

    with FIXTURE.open("rb") as fh:
        up = await client.post(
            "/api/v1/uploads",
            files={"file": (FIXTURE.name, fh, "audio/flac")},
            data={"title": "AMI kickoff excerpt"},
        )
    assert up.status_code == 201, up.text
    meeting_id = up.json()["meeting"]["id"]
    job_id = up.json()["job"]["id"]
    await _run_worker_once()

    job = (await client.get(f"/api/v1/jobs/{job_id}")).json()
    assert job["status"] == "succeeded", job
    stages = {s["stage"]: s for s in job["stages"]}
    from meetmind.pipeline.stages import STAGE_NAMES

    assert list(stages) == STAGE_NAMES
    optional = {"intelligence", "identify_speakers", "correct"}  # need an LLM / profiles / terms
    assert all(s["status"] == "done" for n, s in stages.items() if n not in optional), stages
    assert stages["intelligence"]["status"] in ("done", "skipped")  # needs a reachable LLM
    assert 2 <= stages["diarize"]["metrics"]["num_speakers"] <= 6
    assert stages["align"]["metrics"]["unknown_words"] <= 5

    transcript = (await client.get(f"/api/v1/meetings/{meeting_id}/transcript")).json()
    speakers = transcript["speakers"]
    assert len(speakers) >= 2
    assert speakers[0]["display_name"] == "Speaker 1" and speakers[0]["order_index"] == 0
    segments = transcript["segments"]
    assert segments and all(seg["speaker_id"] for seg in segments)
    # Two different people: the marketing introduction and the manager's monologue.
    marketing = _segment_at(segments, T_MARKETING)["speaker_id"]
    manager = _segment_at(segments, T_MANAGER)["speaker_id"]
    by_id = {s["id"]: s["display_name"] for s in speakers}
    dump = [
        f"[{s['start_s']:.1f}-{s['end_s']:.1f}] {by_id.get(s['speaker_id'])}: {s['text'][:50]}"
        for s in segments
    ]
    assert marketing != manager, "\n".join(dump)
    # Words survived re-segmentation untouched.
    words = [w for seg in segments for w in seg["words"]]
    assert len(words) == transcript["version"]["stats"]["words"]
    assert [w["i"] for w in words] == list(range(len(words)))

    # Talk time per speaker is reported and sums to the speech total.
    listed = (await client.get(f"/api/v1/meetings/{meeting_id}/speakers")).json()
    assert abs(sum(s["share"] for s in listed) - 1.0) < 0.01
    assert all(s["talk_time_s"] > 0 for s in listed)

    # Rename, assign, filter, merge, unmerge.
    sid, other = speakers[0]["id"], speakers[1]["id"]
    renamed = await client.patch(
        f"/api/v1/meetings/{meeting_id}/speakers/{sid}", json={"display_name": "Alice"}
    )
    assert renamed.status_code == 200
    assert next(s for s in renamed.json() if s["id"] == sid)["display_name"] == "Alice"
    me = (await client.get("/api/v1/auth/me")).json()["user"]
    assigned = await client.patch(
        f"/api/v1/meetings/{meeting_id}/speakers/{other}", json={"user_id": me["id"]}
    )
    assert next(s for s in assigned.json() if s["id"] == other)["user_name"] == "Admin"

    filtered = (await client.get(f"/api/v1/meetings/{meeting_id}/transcript?speaker={sid}")).json()
    assert filtered["segments"] and all(s["speaker_id"] == sid for s in filtered["segments"])

    merged = await client.post(
        f"/api/v1/meetings/{meeting_id}/speakers/{other}/merge", json={"into_id": sid}
    )
    assert merged.status_code == 200
    after = (await client.get(f"/api/v1/meetings/{meeting_id}/transcript")).json()
    assert other not in {s["speaker_id"] for s in after["segments"]}
    alice = next(s for s in after["speakers"] if s["id"] == sid)
    assert alice["talk_time_s"] >= next(s for s in listed if s["id"] == sid)["talk_time_s"]
    cycle = await client.post(
        f"/api/v1/meetings/{meeting_id}/speakers/{sid}/merge", json={"into_id": other}
    )
    assert cycle.status_code == 422
    unmerged = await client.post(f"/api/v1/meetings/{meeting_id}/speakers/{other}/unmerge")
    assert unmerged.status_code == 200
    back = (await client.get(f"/api/v1/meetings/{meeting_id}/transcript")).json()
    assert {s["speaker_id"] for s in back["segments"]} >= {sid, other}

    # Reprocess from align reuses diarization and keeps the user's names.
    rep = await client.post(
        f"/api/v1/meetings/{meeting_id}/reprocess", json={"from_stage": "align"}
    )
    assert rep.status_code == 202
    await _run_worker_once()
    job2 = (await client.get(f"/api/v1/jobs/{rep.json()['id']}")).json()
    st2 = {s["stage"]: s["status"] for s in job2["stages"]}
    assert st2["diarize"] == "skipped" and st2["align"] == "done"
    names = {
        s["id"]: s["display_name"]
        for s in (await client.get(f"/api/v1/meetings/{meeting_id}/speakers")).json()
    }
    assert names[sid] == "Alice"
