"""`meetmind glossary ...` commands."""

from __future__ import annotations

import asyncio
from pathlib import Path

import typer

app = typer.Typer(help="Glossary (custom vocabulary) tools", no_args_is_help=True)


@app.command("export-nemo")
def export_nemo(
    output: Path = typer.Option(..., "--output", "-o", help="Key-phrases file to write"),
    org: str | None = typer.Option(
        None, help="Organisation id or name (default: the only organisation)"
    ),
    team: str | None = typer.Option(
        None, help="Team id or name: organisation-wide terms plus this team's terms"
    ),
    all_teams: bool = typer.Option(
        False, "--all-teams", help="Include every team's terms (one shared decoder)"
    ),
) -> None:
    """Write the glossary as a NeMo `boosting_tree.key_phrases_file` (one phrase per line)."""
    from sqlalchemy import func, or_, select

    from meetmind.db.models import GlossaryTerm, Organization, Team
    from meetmind.db.session import dispose_engine, get_session_factory
    from meetmind.glossary.nemo import render_key_phrases
    from meetmind.glossary.service import to_engine_term

    if team and all_teams:
        raise typer.BadParameter("use either --team or --all-teams")

    async def _run() -> tuple[int, str]:
        async with get_session_factory()() as session:
            if org:
                org_row = await session.get(Organization, org) or await session.scalar(
                    select(Organization).where(func.lower(Organization.name) == org.lower())
                )
            else:
                orgs = (await session.scalars(select(Organization).limit(2))).all()
                if len(orgs) > 1:
                    raise typer.BadParameter("several organisations exist; pass --org")
                org_row = orgs[0] if orgs else None
            if org_row is None:
                raise typer.BadParameter("organisation not found")
            stmt = select(GlossaryTerm).where(GlossaryTerm.org_id == org_row.id)
            if team:
                team_row = await session.get(Team, team) or await session.scalar(
                    select(Team).where(
                        Team.org_id == org_row.id, func.lower(Team.name) == team.lower()
                    )
                )
                if team_row is None or team_row.org_id != org_row.id:
                    raise typer.BadParameter("team not found in this organisation")
                stmt = stmt.where(
                    or_(GlossaryTerm.team_id.is_(None), GlossaryTerm.team_id == team_row.id)
                )
            elif not all_teams:
                stmt = stmt.where(GlossaryTerm.team_id.is_(None))
            rows = (await session.scalars(stmt)).all()
            text = render_key_phrases(to_engine_term(r) for r in rows)
        await dispose_engine()
        return len(rows), text

    count, text = asyncio.run(_run())
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8")
    phrases = len(text.splitlines())
    typer.echo(f"Wrote {phrases} key phrase(s) from {count} term(s) to {output}")
