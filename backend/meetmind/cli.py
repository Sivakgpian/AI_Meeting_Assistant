"""MeetMind command line: migrations, bootstrap, worker, benchmarks."""

from __future__ import annotations

import asyncio
from pathlib import Path

import typer

app = typer.Typer(help="MeetMind operations CLI", no_args_is_help=True)


def _register_subcommands() -> None:
    """Command groups living in their own modules (imports inside them stay lazy)."""
    from meetmind.bench.cli import app as bench_app
    from meetmind.glossary.cli import app as glossary_app

    app.add_typer(glossary_app, name="glossary")  # Phase 8 glossary
    app.add_typer(bench_app, name="bench")  # Phase 8 benchmarks


_register_subcommands()


def _alembic_config():  # type: ignore[no-untyped-def]
    from alembic.config import Config

    ini = Path(__file__).resolve().parents[1] / "alembic.ini"
    cfg = Config(str(ini))
    cfg.set_main_option("script_location", str(ini.parent / "alembic"))
    return cfg


@app.command()
def version() -> None:
    """Print the MeetMind version."""
    from meetmind import __version__

    typer.echo(__version__)


@app.command()
def migrate(revision: str = typer.Argument("head")) -> None:
    """Apply database migrations (alembic upgrade)."""
    from alembic import command

    command.upgrade(_alembic_config(), revision)
    typer.echo(f"Migrated to {revision}")


@app.command()
def downgrade(revision: str = typer.Argument("-1")) -> None:
    """Revert database migrations (alembic downgrade)."""
    from alembic import command

    command.downgrade(_alembic_config(), revision)
    typer.echo(f"Downgraded to {revision}")


@app.command("setup-admin")
def setup_admin(
    org_name: str = typer.Option(..., prompt=True),
    email: str = typer.Option(..., prompt=True),
    name: str = typer.Option(..., prompt=True),
    password: str = typer.Option(..., prompt=True, hide_input=True, confirmation_prompt=True),
) -> None:
    """Create the organization and the first admin (same as the /setup page)."""
    from meetmind.auth.service import create_first_admin
    from meetmind.db.session import dispose_engine, get_session_factory

    async def _run() -> None:
        async with get_session_factory()() as session:
            org, user = await create_first_admin(
                session, org_name=org_name, email=email, name=name, password=password
            )
            await session.commit()
            typer.echo(f"Created organization '{org.name}' and admin {user.email}")
        await dispose_engine()

    asyncio.run(_run())


@app.command()
def worker(once: bool = typer.Option(False, help="Process at most one job, then exit")) -> None:
    """Run the processing worker (GPU or CPU, see MM_DEVICE)."""
    from meetmind.worker.main import main

    processed = main(once=once)
    typer.echo(f"Processed {processed} job(s)")


@app.command()
def reprocess(
    meeting: str = typer.Argument(..., help="Meeting id, or a title to match (case-insensitive)"),
    from_stage: str = typer.Option("preprocess", "--from", help="Stage to restart from"),
) -> None:
    """Queue a reprocessing job for a meeting (operator shortcut, no login needed)."""
    from sqlalchemy import func, select

    from meetmind.db.models import Job, JobKind, JobStatus, Meeting
    from meetmind.db.session import dispose_engine, get_session_factory
    from meetmind.jobs import queue
    from meetmind.pipeline.stages import STAGE_NAMES

    if from_stage not in STAGE_NAMES:
        raise typer.BadParameter(f"choose one of {', '.join(STAGE_NAMES)}")

    async def _run() -> None:
        async with get_session_factory()() as session:
            row = await session.get(Meeting, meeting) or await session.scalar(
                select(Meeting).where(func.lower(Meeting.title) == meeting.lower())
            )
            if row is None:
                raise typer.BadParameter(f"no meeting with id or title '{meeting}'")
            active = await session.scalar(
                select(Job).where(
                    Job.meeting_id == row.id,
                    Job.status.in_([JobStatus.queued, JobStatus.running]),
                )
            )
            if active:
                raise typer.BadParameter(f"job {active.id} is already {active.status}")
            job = await queue.enqueue(
                session, meeting=row, kind=JobKind.reprocess, start_stage=from_stage
            )
            await session.commit()
            typer.echo(
                f"Queued job {job.id} for meeting '{row.title}' ({row.id}) from {from_stage}"
            )
        await dispose_engine()

    asyncio.run(_run())


@app.command("system-info")
def system_info() -> None:
    """Show GPU/driver/provider detection as the worker sees it."""
    from meetmind.pipeline.gpu import gpu_info, resolve_device

    typer.echo(gpu_info())
    typer.echo(resolve_device())


@app.command()
def api(host: str = "0.0.0.0", port: int = 8000, reload: bool = False) -> None:  # noqa: S104
    """Run the API server."""
    import uvicorn

    uvicorn.run("meetmind.api.app:app", host=host, port=port, reload=reload)


def _register_enterprise_cli() -> None:  # Phase 7: `meetmind retention|calendar ...`
    from meetmind.cli_enterprise import calendar_app, retention_app

    app.add_typer(retention_app, name="retention")
    app.add_typer(calendar_app, name="calendar")


_register_enterprise_cli()


def _register_speakers_cli() -> None:  # Phase 6: `meetmind speakers calibrate|purge`
    from meetmind.speakers.cli import app as speakers_app

    app.add_typer(speakers_app, name="speakers")


_register_speakers_cli()


def _register_capture_cli() -> None:  # Phase 5: `meetmind capture status|sync`
    from meetmind.capture.cli import app as capture_app

    app.add_typer(capture_app, name="capture")


_register_capture_cli()


if __name__ == "__main__":
    app()
