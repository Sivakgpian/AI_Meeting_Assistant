"""Pure rules of the job runner: lease ownership, progress clamping, stage reuse."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from meetmind.db.models import Job, JobStatus, StageStatus
from meetmind.jobs.queue import owns_lease
from meetmind.pipeline.runner import overall_progress, prior_outputs, reuse_source

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def _job(leased_by: str | None, expires: datetime | None) -> Job:
    return Job(
        id="job1",
        org_id="org",
        meeting_id="m",
        status=JobStatus.running,
        leased_by=leased_by,
        lease_expires_at=expires,
    )


def test_owns_lease_requires_matching_worker_and_unexpired_lease() -> None:
    later = NOW + timedelta(seconds=60)
    assert owns_lease(_job("w1", later), "w1", now=NOW)
    assert not owns_lease(_job("w2", later), "w1", now=NOW)
    assert not owns_lease(_job(None, later), "w1", now=NOW)
    assert not owns_lease(_job("w1", None), "w1", now=NOW)


def test_owns_lease_false_once_expired() -> None:
    assert not owns_lease(_job("w1", NOW - timedelta(seconds=1)), "w1", now=NOW)
    assert not owns_lease(_job("w1", NOW), "w1", now=NOW)  # expiry instant is no longer owned


def test_owns_lease_defaults_to_current_time() -> None:
    assert owns_lease(_job("w1", datetime.now(UTC) + timedelta(hours=1)), "w1")
    assert not owns_lease(_job("w1", datetime.now(UTC) - timedelta(hours=1)), "w1")


def test_overall_progress_linear_within_stage() -> None:
    # preprocess (1.0) done, vad (0.5) halfway, total 2.0 -> 62.5 %
    assert overall_progress(1.0, 0.5, 0.5, 2.0) == 62.5
    assert overall_progress(0.0, 1.0, 0.0, 2.0) == 0.0
    assert overall_progress(2.0, 0.0, 1.0, 2.0) == 100.0


def test_overall_progress_clamps() -> None:
    # Weight already moved into done_weight plus the stage's own share overshoots: clamp.
    assert overall_progress(8.4, 2.5, 1.0, 8.4) == 100.0
    assert overall_progress(1.0, 1.0, 1.7, 2.0) == 100.0  # pct above 1 clamps too
    assert overall_progress(0.0, 1.0, -0.3, 2.0) == 0.0
    assert overall_progress(-5.0, 1.0, 0.0, 2.0) == 0.0
    assert overall_progress(1.0, 1.0, 0.5, 0.0) == 0.0  # degenerate total


def test_prior_outputs_prefers_newest_done_row_per_stage() -> None:
    rows = [
        ("asr", "jobB", StageStatus.done, "h2", {}),
        ("asr", "jobA", StageStatus.done, "h1", {}),
        ("vad", "jobA", StageStatus.done, "h1", {}),
    ]
    assert prior_outputs(rows) == {"asr": ("jobB", "h2"), "vad": ("jobA", "h1")}


def test_prior_outputs_follows_reused_rows_to_their_producer() -> None:
    rows = [
        ("asr", "jobC", StageStatus.skipped, "h1", {"reused": True, "reused_from_job": "jobA"}),
        ("asr", "jobA", StageStatus.done, "h1", {}),
    ]
    assert prior_outputs(rows) == {"asr": ("jobA", "h1")}


def test_prior_outputs_ignores_plain_skips_and_other_statuses() -> None:
    rows = [
        ("diarize", "jobB", StageStatus.skipped, "h2", {"reason": "HF_TOKEN is not set"}),
        ("diarize", "jobB", StageStatus.failed, "h2", {}),
        ("diarize", "jobA", StageStatus.done, "h1", None),
        ("align", "jobB", StageStatus.pending, "h2", {}),
    ]
    assert prior_outputs(rows) == {"diarize": ("jobA", "h1")}


def test_reuse_source_requires_matching_hash() -> None:
    assert reuse_source(("jobA", "h1"), "h1", own_job_id="jobB", explicit=False) == "jobA"
    assert reuse_source(("jobA", "h1"), "h2", own_job_id="jobB", explicit=False) is None
    assert reuse_source(("jobA", None), "h1", own_job_id="jobB", explicit=False) is None
    assert reuse_source(None, "h1", own_job_id="jobB", explicit=False) is None


def test_reuse_source_explicit_stages_only_reuse_own_earlier_attempt() -> None:
    # Reprocess from stage N: on retry, stage N may reuse what this job produced in attempt 1,
    # never another job's output, so an explicit reprocess always runs stages >= N.
    assert reuse_source(("jobB", "h1"), "h1", own_job_id="jobB", explicit=True) == "jobB"
    assert reuse_source(("jobA", "h1"), "h1", own_job_id="jobB", explicit=True) is None
