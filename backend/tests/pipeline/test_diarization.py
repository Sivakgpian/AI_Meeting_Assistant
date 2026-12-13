"""End-to-end diarization on a synthetic two-speaker recording built from LibriSpeech clips.
Needs ffmpeg, the Parakeet model, pyannote weights, and a valid HF_TOKEN; skipped otherwise."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import numpy as np
import pytest
import soundfile as sf

from meetmind.core.settings import get_settings

pytestmark = [pytest.mark.integration, pytest.mark.models, pytest.mark.usefixtures("truncate_db")]

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
ADMIN = {
    "org_name": "FlowIQ",
    "email": "admin@example.com",
    "name": "Admin",
    "password": "AdminPassw0rd!",
}


def _two_speaker_fixture() -> Path:
    """Speaker A (1.flac) then speaker B (3.flac) then A again (2.flac), 0.6 s gaps."""
    target = FIXTURES / "two_speakers.wav"
    if target.exists():
        return target
    parts = []
    for name in ("librispeech_1.flac", "librispeech_3.flac", "librispeech_2.flac"):
        data, sr = sf.read(FIXTURES / name, dtype="float32", always_2d=True)
        mono = data.mean(axis=1)
        if sr != 16000:
            step = sr / 16000
            mono = np.interp(np.arange(0, len(mono), step), np.arange(len(mono)), mono).astype(
                np.float32
            )
        parts.append(mono)
        parts.append(np.zeros(int(0.6 * 16000), dtype=np.float32))
    sf.write(target, np.concatenate(parts), 16000, subtype="PCM_16")
    return target


async def _run_worker_once() -> None:
    from meetmind.worker.main import worker_loop

    assert await worker_loop(asyncio.Event(), once=True) == 1


@pytest.mark.skipif(not get_settings().hf_token, reason="HF_TOKEN not configured")
async def test_two_speakers_are_separated_and_manageable(client: httpx.AsyncClient) -> None:
    fixture = _two_speaker_fixture()
    res = await client.post("/api/v1/auth/setup", json=ADMIN)
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['access_token']}"

    with fixture.open("rb") as fh:
        up = await client.post(
            "/api/v1/uploads",
            files={"file": ("two_speakers.wav", fh, "audio/wav")},
            data={"title": "Two speakers"},
        )
    assert up.status_code == 201, up.text
    meeting_id = up.json()["meeting"]["id"]
    job_id = up.json()["job"]["id"]
    await _run_worker_once()

    job = (await client.get(f"/api/v1/jobs/{job_id}")).json()
    assert job["status"] == "succeeded", job
    stages = {s["stage"]: s for s in job["stages"]}
    assert set(stages) == {"preprocess", "vad", "asr", "diarize", "align", "index"}
    assert all(s["status"] == "done" for s in stages.values())
    assert stages["diarize"]["metrics"]["num_speakers"] >= 2
    assert stages["align"]["metrics"]["unknown_words"] <= 2

    transcript = (await client.get(f"/api/v1/meetings/{meeting_id}/transcript")).json()
    speakers = transcript["speakers"]
    assert len(speakers) >= 2
    assert speakers[0]["display_name"] == "Speaker 1" and speakers[0]["order_index"] == 0
    assert all(seg["speaker_id"] for seg in transcript["segments"])
    # Turns follow the audio: first and last clips share a voice, the middle one differs.
    first = transcript["segments"][0]["speaker_id"]
    middle = next(s for s in transcript["segments"] if s["start_s"] > 11.0 and s["end_s"] < 17.5)
    assert middle["speaker_id"] != first
    # Words survived re-segmentation untouched.
    words = [w for seg in transcript["segments"] for w in seg["words"]]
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
    assert all(s["speaker_id"] == sid for s in after["segments"])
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
