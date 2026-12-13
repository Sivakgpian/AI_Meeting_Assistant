"""Usage numbers for the admin page and the Prometheus text exposition for /metrics.

Everything is computed from the operational tables (jobs, job_stages, meetings, recordings,
meeting_intelligence); there is no separate usage store to drift out of sync.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Float, case, cast, extract, func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from meetmind import __version__
from meetmind.api.schemas.enterprise import StageTiming, UsageMonth, UsageOut
from meetmind.db.models import (
    Job,
    JobKind,
    JobStage,
    JobStatus,
    Meeting,
    MeetingIntelligence,
    Recording,
    StageStatus,
    Team,
)

_STAGE_SECONDS = extract("epoch", JobStage.finished_at - JobStage.started_at)


async def compute_usage(
    session: AsyncSession, org_id: str, start: datetime, end: datetime
) -> UsageOut:
    # Processed audio per team per month: the first successful processing of each meeting
    # (reprocessing does not count the same audio twice).
    processed = (
        select(
            Job.meeting_id.label("meeting_id"),
            func.min(Job.finished_at).label("finished_at"),
        )
        .where(
            Job.org_id == org_id,
            Job.status == JobStatus.succeeded,
            Job.kind == JobKind.process,
        )
        .group_by(Job.meeting_id)
        .subquery()
    )
    # Literal SQL (not bind parameters) so GROUP BY matches the selected expression.
    month = func.to_char(
        func.date_trunc(literal_column("'month'"), processed.c.finished_at),
        literal_column("'YYYY-MM'"),
    )
    rows = await session.execute(
        select(
            month.label("month"),
            Meeting.team_id,
            func.coalesce(Team.name, "No team (private)"),
            func.coalesce(func.sum(Meeting.duration_s), 0.0),
            func.count(Meeting.id),
        )
        .select_from(processed)
        .join(Meeting, Meeting.id == processed.c.meeting_id)
        .outerjoin(Team, Team.id == Meeting.team_id)
        .where(processed.c.finished_at >= start, processed.c.finished_at < end)
        .group_by(month, Meeting.team_id, Team.name)
        .order_by(month, Team.name)
    )
    months = [
        UsageMonth(
            month=m,
            team_id=team_id,
            team_name=team_name,
            audio_hours=round(float(seconds or 0.0) / 3600.0, 3),
            meetings=int(count),
        )
        for m, team_id, team_name, seconds, count in rows.all()
    ]

    meetings_created = await session.scalar(
        select(func.count())
        .select_from(Meeting)
        .where(Meeting.org_id == org_id, Meeting.created_at >= start, Meeting.created_at < end)
    )
    status_rows = await session.execute(
        select(Job.status, func.count())
        .where(Job.org_id == org_id, Job.created_at >= start, Job.created_at < end)
        .group_by(Job.status)
    )
    by_status = {str(s): int(c) for s, c in status_rows.all()}
    finished = by_status.get(JobStatus.succeeded, 0) + by_status.get(JobStatus.failed, 0)
    failure_rate = by_status.get(JobStatus.failed, 0) / finished if finished else 0.0

    stage_rows = await session.execute(
        select(
            JobStage.stage,
            func.count(),
            func.avg(_STAGE_SECONDS),
            func.max(_STAGE_SECONDS),
        )
        .join(Job, Job.id == JobStage.job_id)
        .where(
            Job.org_id == org_id,
            JobStage.status == StageStatus.done,
            JobStage.started_at.is_not(None),
            JobStage.finished_at.is_not(None),
            JobStage.finished_at >= start,
            JobStage.finished_at < end,
        )
        .group_by(JobStage.stage)
    )
    stage_timings = sorted(
        (
            StageTiming(
                stage=stage,
                runs=int(runs),
                avg_s=round(float(avg or 0.0), 2),
                max_s=round(float(mx or 0.0), 2),
            )
            for stage, runs, avg, mx in stage_rows.all()
        ),
        key=lambda t: t.stage,
    )

    llm = (
        await session.execute(
            select(
                func.coalesce(func.sum(MeetingIntelligence.tokens_in), 0),
                func.coalesce(func.sum(MeetingIntelligence.tokens_out), 0),
                func.count(MeetingIntelligence.id),
            )
            .join(Meeting, Meeting.id == MeetingIntelligence.meeting_id)
            .where(
                Meeting.org_id == org_id,
                MeetingIntelligence.created_at >= start,
                MeetingIntelligence.created_at < end,
            )
        )
    ).one()
    storage_bytes = await session.scalar(
        select(func.coalesce(func.sum(Recording.size_bytes), 0))
        .join(Meeting, Meeting.id == Recording.meeting_id)
        .where(Meeting.org_id == org_id)
    )
    queue_depth = await session.scalar(
        select(func.count())
        .select_from(Job)
        .where(Job.org_id == org_id, Job.status == JobStatus.queued)
    )
    running = await session.scalar(
        select(func.count())
        .select_from(Job)
        .where(Job.org_id == org_id, Job.status == JobStatus.running)
    )
    return UsageOut(
        from_=start,
        to=end,
        months=months,
        meetings_created=int(meetings_created or 0),
        jobs_total=sum(by_status.values()),
        jobs_by_status=by_status,
        failure_rate=round(failure_rate, 4),
        stage_timings=stage_timings,
        llm_tokens_in=int(llm[0] or 0),
        llm_tokens_out=int(llm[1] or 0),
        llm_runs=int(llm[2] or 0),
        storage_bytes=int(storage_bytes or 0),
        queue_depth=int(queue_depth or 0),
        running=int(running or 0),
    )


# --- Prometheus text format (no client library; the format is simple and stable) ------------


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _line(name: str, value: float, labels: dict[str, str] | None = None) -> str:
    if labels:
        inner = ",".join(f'{k}="{_escape(v)}"' for k, v in sorted(labels.items()))
        return f"{name}{{{inner}}} {value:g}"
    return f"{name} {value:g}"


async def render_metrics(session: AsyncSession) -> str:
    """Instance-wide metrics (all organizations; there is normally exactly one)."""
    out: list[str] = []

    out += [
        "# HELP meetmind_build_info MeetMind version.",
        "# TYPE meetmind_build_info gauge",
        _line("meetmind_build_info", 1, {"version": __version__}),
    ]

    job_rows = await session.execute(select(Job.status, func.count()).group_by(Job.status))
    counts = {str(s): int(c) for s, c in job_rows.all()}
    out += ["# HELP meetmind_jobs Jobs by status.", "# TYPE meetmind_jobs gauge"]
    for status in JobStatus:
        out.append(_line("meetmind_jobs", counts.get(status.value, 0), {"status": status.value}))

    out += [
        "# HELP meetmind_queue_depth Jobs waiting for a worker.",
        "# TYPE meetmind_queue_depth gauge",
        _line("meetmind_queue_depth", counts.get(JobStatus.queued.value, 0)),
    ]
    oldest = await session.scalar(
        select(func.min(Job.run_after)).where(Job.status == JobStatus.queued)
    )
    wait_s = 0.0
    if oldest is not None:
        now = await session.scalar(select(func.now()))
        wait_s = max(0.0, (now - oldest).total_seconds()) if now else 0.0
    out += [
        "# HELP meetmind_queue_oldest_wait_seconds Age of the oldest runnable queued job.",
        "# TYPE meetmind_queue_oldest_wait_seconds gauge",
        _line("meetmind_queue_oldest_wait_seconds", round(wait_s, 1)),
    ]

    stage_rows = await session.execute(
        select(
            JobStage.stage,
            func.count(),
            func.coalesce(func.sum(_STAGE_SECONDS), 0.0),
            func.coalesce(func.sum(case((JobStage.status == StageStatus.failed, 1), else_=0)), 0),
        )
        .where(JobStage.started_at.is_not(None), JobStage.finished_at.is_not(None))
        .group_by(JobStage.stage)
    )
    out += [
        "# HELP meetmind_stage_duration_seconds Time spent per pipeline stage (finished runs).",
        "# TYPE meetmind_stage_duration_seconds summary",
    ]
    failures: list[str] = []
    for stage, runs, total, failed in stage_rows.all():
        out.append(_line("meetmind_stage_duration_seconds_sum", float(total), {"stage": stage}))
        out.append(_line("meetmind_stage_duration_seconds_count", int(runs), {"stage": stage}))
        failures.append(_line("meetmind_stage_failures", int(failed), {"stage": stage}))
    out += [
        "# HELP meetmind_stage_failures Failed stage runs.",
        "# TYPE meetmind_stage_failures gauge",
    ]
    out += failures

    meeting_rows = await session.execute(
        select(Meeting.status, func.count()).group_by(Meeting.status)
    )
    out += ["# HELP meetmind_meetings Meetings by status.", "# TYPE meetmind_meetings gauge"]
    for meeting_status, count in meeting_rows.all():
        out.append(_line("meetmind_meetings", int(count), {"status": str(meeting_status)}))

    audio_s = await session.scalar(
        select(func.coalesce(func.sum(cast(Meeting.duration_s, Float)), 0.0))
    )
    out += [
        "# HELP meetmind_audio_seconds Total duration of stored meetings.",
        "# TYPE meetmind_audio_seconds gauge",
        _line("meetmind_audio_seconds", round(float(audio_s or 0.0), 1)),
    ]
    storage_bytes = await session.scalar(select(func.coalesce(func.sum(Recording.size_bytes), 0)))
    out += [
        "# HELP meetmind_storage_bytes Bytes of stored recordings and derived audio.",
        "# TYPE meetmind_storage_bytes gauge",
        _line("meetmind_storage_bytes", int(storage_bytes or 0)),
    ]
    tokens = (
        await session.execute(
            select(
                func.coalesce(func.sum(MeetingIntelligence.tokens_in), 0),
                func.coalesce(func.sum(MeetingIntelligence.tokens_out), 0),
            )
        )
    ).one()
    out += [
        "# HELP meetmind_llm_tokens LLM tokens used for meeting notes.",
        "# TYPE meetmind_llm_tokens gauge",
        _line("meetmind_llm_tokens", int(tokens[0] or 0), {"direction": "in"}),
        _line("meetmind_llm_tokens", int(tokens[1] or 0), {"direction": "out"}),
    ]
    return "\n".join(out) + "\n"
