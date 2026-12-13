"""`meetmind capture ...` commands (Phase 5)."""

from __future__ import annotations

import asyncio

import typer

app = typer.Typer(help="Meeting capture (Attendee bots)", no_args_is_help=True)


@app.command()
def status() -> None:
    """Show whether bot capture and webhooks are configured."""
    from meetmind.capture.service import capture_status

    s = capture_status()
    typer.echo(f"capture configured: {s.configured}" + (f" ({s.reason})" if s.reason else ""))
    typer.echo(
        f"webhooks configured: {s.webhook_configured}"
        + (f" ({s.webhook_reason})" if s.webhook_reason else "")
    )
    typer.echo(f"webhook url sent to Attendee: {s.webhook_url or '(none: project-level/polling)'}")
    typer.echo(f"bot display name: {s.bot_display_name}")
    typer.echo(f"worker sync interval: {s.sync_interval_s}s")


@app.command()
def sync() -> None:
    """Poll every active bot at Attendee once and fetch finished recordings."""
    from meetmind.capture.attendee import configuration_problem
    from meetmind.capture.service import sync_active_bots
    from meetmind.core.redis import close_redis
    from meetmind.db.session import dispose_engine

    problem = configuration_problem()
    if problem:
        typer.echo(f"Bot capture is not configured: {problem}", err=True)
        raise typer.Exit(code=1)

    async def _run() -> None:
        try:
            result = await sync_active_bots()
        finally:
            await close_redis()
            await dispose_engine()
        typer.echo(
            f"checked {result.checked} bot(s), stored {result.fetched} recording(s), "
            f"{result.failed} failed"
        )
        for error in result.errors:
            typer.echo(f"  error: {error}", err=True)

    asyncio.run(_run())
