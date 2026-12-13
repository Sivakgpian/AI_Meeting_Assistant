"""Phase 6 with the real models: upload the AMI excerpt, enroll the project manager from a
12 s clip of the same excerpt through the API (real ffmpeg decode, real WeSpeaker embedding in
the child process), reprocess from identify_speakers, and check that the manager's cluster gets
the enrolled user while the marketing expert's does not.

The enrollment clip comes from the same 60 s recording, so this proves the plumbing and the
model end to end, not cross-session accuracy (see `meetmind speakers calibrate` and
docs/BENCHMARKS.md for the separation numbers). Needs ffmpeg, the Parakeet and pyannote weights
and HF_TOKEN; several minutes on CPU."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from meetmind.core.settings import get_settings
from meetmind.speakers.consent import CONSENT_VERSION

pytestmark = [pytest.mark.integration, pytest.mark.models, pytest.mark.usefixtures("truncate_db")]

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "ami_es2002a_4spk_60s.flac"
ADMIN = {
    "org_name": "FlowIQ",
    "email": "admin@example.com",
    "name": "Admin",
    "password": "AdminPassw0rd!",
}
T_MARKETING = 7.0  # marketing expert introduces himself (5.5-8.0 s)
T_MANAGER = 20.0  # project manager holds the floor (16.1-25.3 s)
ENROLL_START, ENROLL_LEN = 14.5, 12.0


def _segment_at(segments: list[dict[str, Any]], t: float) -> dict[str, Any]:
    for seg in segments:
        if seg["start_s"] <= t <= seg["end_s"]:
            return seg
    return min(segments, key=lambda s: abs((s["start_s"] + s["end_s"]) / 2 - t))


async def _run_worker_once(client: httpx.AsyncClient) -> None:
    from meetmind.worker.main import worker_loop

    assert await worker_loop(asyncio.Event(), once=True) == 1
    # Diarization on a busy CPU can outlast the 15-minute access token: sign in again.
    res = await client.post(
        "/api/v1/auth/login", json={"email": ADMIN["email"], "password": ADMIN["password"]}
    )
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['access_token']}"


@pytest.mark.skipif(not get_settings().hf_token, reason="HF_TOKEN not configured")
async def test_enrolled_speaker_is_identified(client: httpx.AsyncClient) -> None:
    res = await client.post("/api/v1/auth/setup", json=ADMIN)
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['access_token']}"
    me = res.json()["user"]

    with FIXTURE.open("rb") as fh:
        up = await client.post(
            "/api/v1/uploads",
            files={"file": (FIXTURE.name, fh, "audio/flac")},
            data={"title": "AMI kickoff excerpt"},
        )
    assert up.status_code == 201, up.text
    meeting_id = up.json()["meeting"]["id"]
    await _run_worker_once(client)
    job = (await client.get(f"/api/v1/jobs/{up.json()['job']['id']}")).json()
    assert job["status"] == "succeeded", job
    stages = {s["stage"]: s for s in job["stages"]}
    assert stages["identify_speakers"]["status"] == "skipped"
    assert "no enrolled voice profiles" in stages["identify_speakers"]["metrics"]["reason"]

    # Enroll the admin (playing the project manager) with a clip of the manager's monologue.
    consent = await client.post(
        "/api/v1/speaker-profiles/me/consent", json={"consent_text_version": CONSENT_VERSION}
    )
    assert consent.status_code == 200, consent.text
    tmp = Path(tempfile.mkdtemp(prefix="enroll-test-"))
    try:
        clip = tmp / "manager.wav"
        ffmpeg = shutil.which("ffmpeg")
        assert ffmpeg
        subprocess.run(
            [ffmpeg, "-y", "-v", "error", "-ss", str(ENROLL_START), "-t", str(ENROLL_LEN)]
            + ["-i", str(FIXTURE), "-ac", "1", "-ar", "16000", str(clip)],
            check=True,
        )
        t0 = time.perf_counter()
        with clip.open("rb") as fh:
            enrolled = await client.post(
                "/api/v1/speaker-profiles/me/enroll",
                files={"file": ("manager.wav", fh, "audio/wav")},
                timeout=600,
            )
        print(f"enroll request: {time.perf_counter() - t0:.1f} s, {enrolled.json()}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    assert enrolled.status_code == 200, enrolled.text
    assert enrolled.json()["profile"]["sample_count"] == 1
    assert enrolled.json()["speech_s"] >= 5

    rep = await client.post(
        f"/api/v1/meetings/{meeting_id}/reprocess", json={"from_stage": "identify_speakers"}
    )
    assert rep.status_code == 202, rep.text
    await _run_worker_once(client)
    job2 = (await client.get(f"/api/v1/jobs/{rep.json()['id']}")).json()
    assert job2["status"] == "succeeded", job2
    ident = next(s for s in job2["stages"] if s["stage"] == "identify_speakers")
    assert ident["status"] == "done", ident
    metrics = ident["metrics"]
    print("identify_speakers metrics:", metrics)  # recorded in docs/BENCHMARKS.md

    transcript = (await client.get(f"/api/v1/meetings/{meeting_id}/transcript")).json()
    segments = transcript["segments"]
    by_id = {s["id"]: s for s in transcript["speakers"]}
    manager = by_id[_segment_at(segments, T_MANAGER)["speaker_id"]]
    marketing = by_id[_segment_at(segments, T_MARKETING)["speaker_id"]]
    assert manager["user_id"] == me["id"] and manager["source"] == "voiceprint", metrics
    assert manager["display_name"] == "Admin"
    assert manager["confidence"] >= get_settings().speaker_match_threshold
    assert marketing["id"] != manager["id"] and marketing["user_id"] is None, metrics
    assert metrics["matched"] == 1
