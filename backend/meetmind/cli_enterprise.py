"""Phase 7 CLI: `meetmind retention run|status` and `meetmind calendar sync`."""

from __future__ import annotations

import asyncio

import typer

retention_app = typer.Typer(help="Retention and secure deletion", no_args_is_help=True)
calendar_app = typer.Typer(help="Calendar connections and auto-join", no_args_is_help=True)


@retention_app.command("run")
def retention_run() -> None:
    """Delete meetings past each organization's retention, purge dead share links/API keys,
    and expire speaker profiles. Safe to repeat."""
    from meetmind.api.routers.enterprise_admin import remember_retention_run
    from meetmind.core.redis import close_redis
    from meetmind.db.base import utcnow
    from meetmind.db.session import dispose_engine, get_session_factory
    from meetmind.retention.service import run_retention

    async def _run() -> None:
        now = utcnow()
        report = await run_retention(get_session_factory(), now=now)
        await remember_retention_run(now)
        profiles = report.speaker_profiles_purged
        typer.echo(
            f"Deleted {report.meetings_deleted} meeting(s) ({report.objects_deleted} storage "
            f"objects); purged {report.share_links_purged} share link(s), "
            f"{report.api_keys_purged} API key(s), speaker profiles: "
            f"{profiles if profiles is not None else 'n/a'}"
        )
        for error in report.errors:
            typer.echo(f"error: {error}", err=True)
        await close_redis()
        await dispose_engine()
        if report.errors:
            raise typer.Exit(code=1)

    asyncio.run(_run())


@retention_app.command("status")
def retention_status() -> None:
    """Show each organization's retention policy and how many meetings the next run deletes."""
    from sqlalchemy import select

    from meetmind.db.base import utcnow
    from meetmind.db.models import Organization
    from meetmind.db.session import dispose_engine, get_session_factory
    from meetmind.retention.service import count_expired, org_retention_days

    async def _run() -> None:
        async with get_session_factory()() as session:
            for org in (await session.scalars(select(Organization))).all():
                days = org_retention_days(org)
                due = await count_expired(session, org, utcnow())
                policy = f"{days} days" if days else "keep forever"
                typer.echo(f"{org.name}: {policy}; {due} meeting(s) due for deletion")
        await dispose_engine()

    asyncio.run(_run())


@calendar_app.command("sync")
def calendar_sync(
    schedule: bool = typer.Option(True, help="Also schedule bots for auto-join events due now"),
) -> None:
    """Fetch every connected calendar now (the worker does this every 5 minutes)."""
    from meetmind.calendar.service import schedule_due_events, sync_all
    from meetmind.db.session import dispose_engine, get_session_factory

    async def _run() -> None:
        result = await sync_all(get_session_factory())
        typer.echo(
            f"Synced {result['ok']} of {result['connections']} calendar(s); "
            f"{result['failed']} failed"
        )
        if schedule:
            async with get_session_factory()() as session:
                handled = await schedule_due_events(session)
                await session.commit()
            typer.echo(f"Auto-join: {handled} event(s) handled")
        await dispose_engine()

    asyncio.run(_run())
