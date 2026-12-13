"""End-to-end: upload a real recording, run the worker once, read the transcript, reprocess,
edit, delete. Needs ffmpeg and the Parakeet ONNX model (downloaded on first run)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

pytestmark = [pytest.mark.integration, pytest.mark.models, pytest.mark.usefixtures("truncate_db")]

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "librispeech_1.flac"
ADMIN = {
    "org_name": "FlowIQ",
    "email": "admin@example.com",
    "name": "Admin",
    "password": "AdminPassw0rd!",
}


async def _run_worker_once() -> None:
    from meetmind.worker.main import worker_loop

    stop = asyncio.Event()
    processed = await worker_loop(stop, once=True)
    assert processed == 1


@pytest.mark.skipif(not FIXTURE.exists(), reason="fixture audio missing")
async def test_upload_process_transcript_reprocess_edit_delete(client: httpx.AsyncClient) -> None:
    res = await client.post("/api/v1/auth/setup", json=ADMIN)
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['access_token']}"
    team = (await client.post("/api/v1/teams", json={"name": "Platform"})).json()

    with FIXTURE.open("rb") as fh:
        up = await client.post(
            "/api/v1/uploads",
            files={"file": ("librispeech_1.flac", fh, "audio/flac")},
            data={"title": "Stew for dinner", "team_id": team["id"], "visibility": "team"},
        )
    assert up.status_code == 201, up.text
    meeting_id = up.json()["meeting"]["id"]
    job_id = up.json()["job"]["id"]
    assert up.json()["meeting"]["status"] == "processing"
    assert up.json()["job"]["status"] == "queued"

    await _run_worker_once()

    job = (await client.get(f"/api/v1/jobs/{job_id}")).json()
    assert job["status"] == "succeeded", job
    stages = {s["stage"]: s for s in job["stages"]}
    from meetmind.pipeline.stages import STAGE_NAMES

    assert list(stages) == STAGE_NAMES  # stage rows are created in pipeline order
    assert all(stages[name]["status"] == "done" for name in ("preprocess", "vad", "asr", "index"))
    # Voice profiles and glossary terms are optional per organization.
    assert stages["identify_speakers"]["status"] in ("done", "skipped")
    assert stages["correct"]["status"] in ("done", "skipped")
    # Diarization runs when HF_TOKEN is configured, otherwise it is skipped with a reason; the
    # LLM stage likewise depends on a reachable model server.
    assert stages["diarize"]["status"] in ("done", "skipped")
    assert stages["align"]["status"] in ("done", "skipped")
    assert stages["intelligence"]["status"] in ("done", "skipped")
    if stages["diarize"]["status"] == "skipped":
        assert "HF_TOKEN" in stages["diarize"]["metrics"]["reason"]
    if stages["intelligence"]["status"] == "skipped":
        assert stages["intelligence"]["metrics"]["reason"]
    assert stages["vad"]["metrics"]["regions"] >= 1
    assert stages["asr"]["metrics"]["words"] > 15
    assert stages["asr"]["metrics"]["device"] == "cpu"

    detail = (await client.get(f"/api/v1/meetings/{meeting_id}")).json()
    assert detail["status"] == "ready"
    assert 10 < detail["duration_s"] < 11
    kinds = {r["kind"] for r in detail["recordings"]}
    # A diarization artifact is present too when HF_TOKEN is configured.
    assert kinds >= {"original", "normalized", "peaks"}
    assert kinds <= {"original", "normalized", "peaks", "diarization"}
    assert detail["current_version_id"]

    transcript = (await client.get(f"/api/v1/meetings/{meeting_id}/transcript")).json()
    assert transcript["version"]["kind"] == "asr_raw"
    text = " ".join(seg["text"] for seg in transcript["segments"]).lower()
    assert "stew" in text and "dinner" in text and "potatoes" in text
    words = [w for seg in transcript["segments"] for w in seg["words"]]
    assert words and all(a["e"] <= b["s"] + 1e-6 for a, b in zip(words, words[1:], strict=False))
    assert all(0 <= w["s"] <= 11 for w in words)

    peaks = await client.get(f"/api/v1/meetings/{meeting_id}/peaks")
    assert peaks.status_code == 200 and peaks.json()["length"] > 100
    audio = await client.get(f"/api/v1/meetings/{meeting_id}/audio")
    assert audio.status_code == 200 and audio.json()["url"]
    # Signed proxy link streams without a bearer token and honours Range requests.
    stream_path = audio.json()["url"].removeprefix("/api/v1")
    client.headers.pop("Authorization")
    full = await client.get(f"/api/v1{stream_path}")
    assert full.status_code == 200 and full.headers["accept-ranges"] == "bytes"
    assert int(full.headers["content-length"]) == len(full.content) > 100_000
    part = await client.get(f"/api/v1{stream_path}", headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and len(part.content) == 100
    assert part.headers["content-range"].startswith("bytes 100-199/")
    assert part.content == full.content[100:200]
    bad = await client.get(f"/api/v1{stream_path}".replace("sig=", "sig=0"))
    assert bad.status_code == 401
    client.headers["Authorization"] = f"Bearer {res.json()['access_token']}"

    # Reprocess from ASR only: preprocess and vad are reused, a second version becomes current.
    rep = await client.post(f"/api/v1/meetings/{meeting_id}/reprocess", json={"from_stage": "asr"})
    assert rep.status_code == 202, rep.text
    await _run_worker_once()
    job2 = (await client.get(f"/api/v1/jobs/{rep.json()['id']}")).json()
    assert job2["status"] == "succeeded", job2
    st2 = {s["stage"]: s["status"] for s in job2["stages"]}
    assert st2["preprocess"] == "skipped" and st2["vad"] == "skipped"
    assert st2["asr"] == "done" and st2["index"] == "done"
    versions = (await client.get(f"/api/v1/meetings/{meeting_id}/versions")).json()
    assert len(versions) == 2 and sum(v["is_current"] for v in versions) == 1

    # Editing creates a user_edited version; the ASR version is untouched.
    seg0 = transcript["segments"][0]
    current = (await client.get(f"/api/v1/meetings/{meeting_id}/transcript")).json()
    target = current["segments"][0]
    edited = await client.patch(
        f"/api/v1/meetings/{meeting_id}/segments/{target['id']}", json={"text": "Edited text here"}
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["version"]["kind"] == "user_edited"
    assert edited.json()["segments"][0]["text"] == "Edited text here"
    assert len(edited.json()["segments"][0]["words"]) == 3
    versions = (await client.get(f"/api/v1/meetings/{meeting_id}/versions")).json()
    assert len(versions) == 3
    original_version = (
        await client.get(
            f"/api/v1/meetings/{meeting_id}/transcript?version={transcript['version']['id']}"
        )
    ).json()
    assert original_version["segments"][0]["text"] == seg0["text"]

    # Restore the first ASR version and verify listing + delete.
    restored = await client.post(
        f"/api/v1/meetings/{meeting_id}/versions/{transcript['version']['id']}/restore"
    )
    assert restored.status_code == 200 and restored.json()["is_current"] is True
    listing = (await client.get("/api/v1/meetings")).json()
    assert listing["total"] == 1 and listing["items"][0]["latest_job"]["status"] == "succeeded"
    gone = await client.delete(f"/api/v1/meetings/{meeting_id}")
    assert gone.status_code == 200
    assert (await client.get(f"/api/v1/meetings/{meeting_id}")).status_code == 404
