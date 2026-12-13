"""Phase 4 end to end: full-text search (visibility, phrases, filters, notes, ranking, current
versions only, deletion), exports in every format with auth and audit, and a latency
measurement on a seeded 100 meetings x 200 segments dataset."""

from __future__ import annotations

import importlib.util
import io
import json
import random
import statistics
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import insert, select

from meetmind.core.ids import new_id
from meetmind.db.models import (
    ActionItem,
    AuditLog,
    Meeting,
    MeetingIntelligence,
    MeetingSpeaker,
    MeetingStatus,
    SpeakerSource,
    TranscriptKind,
    TranscriptSegment,
    TranscriptVersion,
    TranscriptWord,
    User,
)
from meetmind.db.session import get_session_factory
from meetmind.search.documents import refresh_meeting_search

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("truncate_db")]

ADMIN = {
    "org_name": "FlowIQ",
    "email": "admin@example.com",
    "name": "Admin",
    "password": "AdminPassw0rd!",
}
BASE_DAY = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)

Line = tuple[float, float, str, str]


async def _setup(client: httpx.AsyncClient) -> dict[str, Any]:
    res = await client.post("/api/v1/auth/setup", json=ADMIN)
    assert res.status_code == 200, res.text
    admin = res.json()
    client.headers["Authorization"] = f"Bearer {admin['access_token']}"
    team_a = (await client.post("/api/v1/teams", json={"name": "Alpha"})).json()["id"]
    team_b = (await client.post("/api/v1/teams", json={"name": "Beta"})).json()["id"]
    invite = await client.post(
        "/api/v1/invites",
        json={"email": "member@example.com", "team_id": team_a, "team_role": "member"},
    )
    token = invite.json()["link"].rsplit("/", 1)[-1]
    admin_auth = client.headers.pop("Authorization")
    accepted = await client.post(
        f"/api/v1/auth/invites/{token}/accept",
        json={"name": "Member", "password": "MemberPassw0rd!"},
    )
    assert accepted.status_code == 200, accepted.text
    client.headers["Authorization"] = admin_auth
    return {
        "admin_id": admin["user"]["id"],
        "member_id": accepted.json()["user"]["id"],
        "member_headers": {"Authorization": f"Bearer {accepted.json()['access_token']}"},
        "team_a": team_a,
        "team_b": team_b,
    }


async def _seed(
    *,
    owner_id: str,
    team_id: str | None,
    title: str,
    lines: list[Line],
    visibility: str = "team",
    platform: str = "meet",
    starts_at: datetime = BASE_DAY,
    speakers: dict[str, str] | None = None,
    merged: dict[str, str] | None = None,
    old_lines: list[Line] | None = None,
    notes: dict[str, Any] | None = None,
    action_items: list[str] | None = None,
) -> dict[str, str]:
    """A ready meeting with a current transcript (+ optional older version), speakers (optional
    merges key -> into key) and optional current notes. Returns ids."""
    speakers = speakers or {"S0": "Alice", "S1": "Bob"}
    async with get_session_factory()() as session:
        org_id = await session.scalar(select(User.org_id).where(User.id == owner_id))
        meeting = Meeting(
            org_id=org_id,
            owner_user_id=owner_id,
            team_id=team_id,
            title=title,
            visibility=visibility,
            platform=platform,
            starts_at=starts_at,
            duration_s=max((e for _, e, _, _ in lines), default=0.0),
            status=MeetingStatus.ready,
        )
        session.add(meeting)
        await session.flush()
        ids = {"meeting": meeting.id}
        rows: dict[str, MeetingSpeaker] = {}
        for n, (key, name) in enumerate(speakers.items()):
            row = MeetingSpeaker(
                meeting_id=meeting.id,
                key=key,
                display_name=name,
                source=SpeakerSource.diarization,
                order_index=n,
            )
            session.add(row)
            rows[key] = row
        await session.flush()
        for key, into in (merged or {}).items():
            rows[key].merged_into_id = rows[into].id
        versions = [(old_lines, False)] if old_lines else []
        versions.append((lines, True))
        for content, current in versions:
            version = TranscriptVersion(
                meeting_id=meeting.id, kind=TranscriptKind.asr_raw, is_current=current, stats={}
            )
            session.add(version)
            await session.flush()
            ids["version" if current else "old_version"] = version.id
            word_idx = 0
            for i, (start, end, key, text) in enumerate(content):
                seg = TranscriptSegment(
                    version_id=version.id,
                    idx=i,
                    start_s=start,
                    end_s=end,
                    text=text,
                    speaker_key=key,
                )
                session.add(seg)
                await session.flush()
                tokens = text.split()
                step = (end - start) / len(tokens)
                for j, tok in enumerate(tokens):
                    session.add(
                        TranscriptWord(
                            version_id=version.id,
                            segment_id=seg.id,
                            idx=word_idx,
                            start_s=round(start + j * step, 3),
                            end_s=round(start + (j + 1) * step, 3),
                            text=tok,
                        )
                    )
                    word_idx += 1
        if notes is not None:
            intel = MeetingIntelligence(
                meeting_id=meeting.id,
                version_id=ids["version"],
                is_current=True,
                provider="test",
                model="seeded",
                prompt_version="test",
                payload=notes,
            )
            session.add(intel)
            await session.flush()
            for idx, text in enumerate(action_items or []):
                item = ActionItem(
                    org_id=org_id,
                    meeting_id=meeting.id,
                    intelligence_id=intel.id,
                    idx=idx,
                    text=text,
                    owner_name="Bob",
                    due_text="Friday",
                )
                session.add(item)
                await session.flush()
                ids[f"item{idx}"] = item.id
            await session.flush()
            await refresh_meeting_search(session, meeting.id)
        await session.commit()
        return ids


def _titles(body: dict[str, Any]) -> list[str]:
    return [item["title"] for item in body["items"]]


def _hits(parts: list[dict[str, Any]]) -> list[str]:
    return [p["text"] for p in parts if p["hit"]]


async def test_search_visibility_phrases_filters_notes_ranking(client: httpx.AsyncClient) -> None:
    env = await _setup(client)
    admin, member = env["admin_id"], env["member_id"]
    roadmap = await _seed(
        owner_id=admin,
        team_id=env["team_a"],
        title="Budget roadmap planning",
        lines=[
            (0.0, 4.0, "S0", "Welcome everyone, let's talk about the roadmap."),
            (4.5, 9.0, "S1", "The budget proposal is due on Friday."),
            (9.5, 14.0, "S0", "We need a bigger budget for the launch budget review."),
            (14.5, 19.0, "S2", "Marketing will cover part of the budget."),
        ],
        speakers={"S0": "Alice", "S1": "Bob", "S2": "Carol"},
        merged={"S2": "S1"},  # Carol was merged into Bob: her lines resolve to Bob
        old_lines=[(0.0, 3.0, "S0", "An outdated zebracorn sentence.")],
    )
    hiring = await _seed(
        owner_id=admin,
        team_id=env["team_b"],
        title="Hiring sync",
        platform="zoom",
        starts_at=BASE_DAY + timedelta(days=5),
        lines=[(0.0, 5.0, "S0", "We have budget for one hire this quarter.")],
    )
    await _seed(
        owner_id=admin,
        team_id=env["team_a"],
        title="Private chat",
        visibility="private",
        lines=[(0.0, 5.0, "S0", "My personal budget concern.")],
    )
    await _seed(
        owner_id=member,
        team_id=env["team_a"],
        title="Member notes to self",
        visibility="private",
        starts_at=BASE_DAY + timedelta(days=2),
        lines=[(0.0, 5.0, "S0", "Remember the budget spreadsheet.")],
    )
    review = await _seed(
        owner_id=admin,
        team_id=env["team_a"],
        title="Quarterly review",
        starts_at=BASE_DAY + timedelta(days=10),
        lines=[(0.0, 5.0, "S0", "Numbers look fine this quarter.")],
        notes={
            "overview": "The team approved the kangaroo initiative for next year.",
            "key_points": ["Hiring freeze lifted"],
            "keywords": ["marsupial"],
            "decisions": [{"text": "Ship in March"}],
        },
        action_items=["Draft the launch plan"],
    )

    # Org admin sees every meeting; ranking puts the meeting with the title match and the most
    # mentions first.
    res = await client.get("/api/v1/search", params={"q": "budget"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total_meetings"] == 4
    assert body["total_segments"] == 6  # 3 in the roadmap meeting + one in each of the others
    assert _titles(body)[0] == "Budget roadmap planning"
    first = body["items"][0]
    assert first["segment_matches"] == 3 and first["notes_match"] is False
    assert _hits(first["title_snippet"]) == ["Budget"]
    assert first["team_name"] == "Alpha" and first["platform"] == "meet"
    seg = first["segments"][0]
    assert seg["start_s"] in (4.5, 9.5, 14.5)
    assert any(_hits(s["snippet"]) for s in first["segments"])
    assert {s["speaker_name"] for s in first["segments"]} <= {"Alice", "Bob"}
    merged_line = next(s for s in first["segments"] if s["start_s"] == 14.5)
    assert merged_line["speaker_name"] == "Bob"  # Carol merged into Bob
    assert body["took_ms"] >= 0

    # A team member sees team-visible meetings of their teams and their own private ones only.
    res = await client.get("/api/v1/search", params={"q": "budget"}, headers=env["member_headers"])
    assert sorted(_titles(res.json())) == ["Budget roadmap planning", "Member notes to self"]

    # Phrase queries respect word order; only current versions are searched.
    res = await client.get("/api/v1/search", params={"q": '"budget proposal"'})
    assert _titles(res.json()) == ["Budget roadmap planning"]
    assert (await client.get("/api/v1/search", params={"q": '"proposal budget"'})).json()[
        "total_meetings"
    ] == 0
    assert (await client.get("/api/v1/search", params={"q": "zebracorn"})).json()[
        "total_meetings"
    ] == 0
    # Exclusion works per segment: the only budget line of "Hiring sync" mentions a hire.
    exclude = await client.get("/api/v1/search", params={"q": "budget -hire"})
    assert "Hiring sync" not in _titles(exclude.json())
    assert "Budget roadmap planning" in _titles(exclude.json())

    # Filters: platform, team, speaker (resolved through merges), dates.
    res = await client.get("/api/v1/search", params={"q": "budget", "platform": "zoom"})
    assert _titles(res.json()) == ["Hiring sync"]
    res = await client.get("/api/v1/search", params={"q": "budget", "team_id": env["team_b"]})
    assert _titles(res.json()) == ["Hiring sync"]
    res = await client.get("/api/v1/search", params={"q": "budget", "speaker": "bob"})
    body = res.json()
    assert _titles(body) == ["Budget roadmap planning"]
    assert body["total_segments"] == 2  # Bob's own line + Carol's merged line
    assert {s["speaker_name"] for s in body["items"][0]["segments"]} == {"Bob"}
    res = await client.get(
        "/api/v1/search", params={"q": "budget", "from": "2026-12-04", "to": "2026-12-06"}
    )
    assert _titles(res.json()) == ["Hiring sync"]
    res = await client.get("/api/v1/search", params={"q": "budget", "to": "2026-12-01"})
    assert sorted(_titles(res.json())) == ["Budget roadmap planning", "Private chat"]

    # Notes match (overview, keywords, action items) with a highlighted notes snippet.
    res = await client.get("/api/v1/search", params={"q": "kangaroo"})
    body = res.json()
    assert _titles(body) == ["Quarterly review"]
    hit = body["items"][0]
    assert hit["notes_match"] is True and hit["segments"] == []
    assert _hits(hit["notes_snippet"]) == ["kangaroo"]
    assert _titles((await client.get("/api/v1/search", params={"q": "marsupial"})).json()) == [
        "Quarterly review"
    ]
    # Editing an action item updates the search document.
    patched = await client.patch(
        f"/api/v1/meetings/{review['meeting']}/action-items/{review['item0']}",
        json={"text": "Order platypus stickers"},
    )
    assert patched.status_code == 200, patched.text
    assert _titles((await client.get("/api/v1/search", params={"q": "platypus"})).json()) == [
        "Quarterly review"
    ]
    assert (await client.get("/api/v1/search", params={"q": "launch plan"})).json()[
        "total_meetings"
    ] == 0
    # A speaker filter ignores notes (they are not attributable to a speaker).
    assert (
        await client.get("/api/v1/search", params={"q": "kangaroo", "speaker": "Alice"})
    ).json()["total_meetings"] == 0
    # Renaming a meeting re-indexes its title (generated column).
    renamed = await client.patch(
        f"/api/v1/meetings/{review['meeting']}", json={"title": "Wombat retrospective"}
    )
    assert renamed.status_code == 200
    assert _titles((await client.get("/api/v1/search", params={"q": "wombat"})).json()) == [
        "Wombat retrospective"
    ]

    # Paging and totals.
    page = (await client.get("/api/v1/search", params={"q": "budget", "limit": 2})).json()
    assert len(page["items"]) == 2 and page["total_meetings"] == 4
    rest = (
        await client.get("/api/v1/search", params={"q": "budget", "limit": 2, "offset": 2})
    ).json()
    assert len(rest["items"]) == 2
    assert not set(_titles(page)) & set(_titles(rest))

    # Stop-word-only and empty queries.
    assert (await client.get("/api/v1/search", params={"q": "the"})).json()["items"] == []
    assert (await client.get("/api/v1/search", params={"q": ""})).status_code == 422
    # Exclusion-only queries would scan every line; they are refused with a clear message.
    excl_only = await client.get("/api/v1/search", params={"q": "-budget"})
    assert excl_only.status_code == 422, excl_only.text
    assert "exclusions" in excl_only.text
    assert (await client.get("/api/v1/search", params={"q": "-budget -hire"})).status_code == 422
    assert (
        await client.get("/api/v1/search", params={"q": "x", "from": "nope"})
    ).status_code == 422
    admin_auth = client.headers.pop("Authorization")
    assert (await client.get("/api/v1/search", params={"q": "budget"})).status_code == 401
    client.headers["Authorization"] = admin_auth

    # Deleting a meeting removes it from search.
    deleted = await client.delete(f"/api/v1/meetings/{hiring['meeting']}")
    assert deleted.status_code == 200, deleted.text
    assert "Hiring sync" not in _titles(
        (await client.get("/api/v1/search", params={"q": "budget"})).json()
    )
    still = (await client.get("/api/v1/search", params={"q": "roadmap"})).json()
    assert [i["meeting_id"] for i in still["items"]] == [roadmap["meeting"]]


async def test_exports_all_formats_auth_and_audit(client: httpx.AsyncClient) -> None:
    from docx import Document

    env = await _setup(client)
    admin = env["admin_id"]
    ids = await _seed(
        owner_id=admin,
        team_id=env["team_a"],
        title="Kickoff: Ünïcode & co",
        lines=[
            (0.0, 4.0, "S0", "Welcome everyone, let's start the kickoff meeting."),
            (4.5, 9.0, "S1", "I will send the budget proposal by Friday."),
            (65.0, 80.0, "S0", " ".join(f"token{i}" for i in range(40))),
        ],
        old_lines=[(0.0, 3.0, "S0", "An outdated zebracorn sentence.")],
        notes={
            "overview": "Kickoff of the remote control project.",
            "key_points": ["Budget due Friday"],
            "decisions": [{"text": "Use the blue design"}],
            "questions": [{"question": "Who owns QA?", "answer": "Carol", "asked_by": "Alice"}],
            "keywords": ["kickoff"],
        },
        action_items=["Send the budget proposal"],
    )
    hidden = await _seed(
        owner_id=admin,
        team_id=env["team_b"],
        title="Beta only",
        lines=[(0.0, 2.0, "S0", "Secret beta things.")],
    )
    base = f"/api/v1/meetings/{ids['meeting']}/export"
    expected_types = {
        "txt": "text/plain",
        "json": "application/json",
        "srt": "application/x-subrip",
        "vtt": "text/vtt",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "pdf": "application/pdf",
    }
    bodies: dict[str, bytes] = {}
    for fmt, media in expected_types.items():
        res = await client.get(base, params={"format": fmt})
        assert res.status_code == 200, (fmt, res.text)
        assert res.headers["content-type"].startswith(media)
        disposition = res.headers["content-disposition"]
        assert disposition.startswith('attachment; filename="kickoff-unicode-co-2026-12-01.')
        assert f'.{fmt}"' in disposition and "filename*=UTF-8''" in disposition
        assert int(res.headers["content-length"]) == len(res.content)
        bodies[fmt] = res.content

    txt = bodies["txt"].decode()
    assert txt.startswith("Kickoff: Ünïcode & co\n")
    assert "Participants: Alice, Bob" in txt
    assert "Kickoff of the remote control project." in txt
    assert "- [ ] Send the budget proposal (owner: Bob; due: Friday)" in txt
    assert "[00:04] Bob: I will send the budget proposal by Friday." in txt
    assert "[01:05] Alice: token0" in txt
    assert txt.index("MEETING NOTES") < txt.index("TRANSCRIPT")

    data = json.loads(bodies["json"])
    assert data["meeting"]["title"] == "Kickoff: Ünïcode & co"
    assert [s["name"] for s in data["speakers"]] == ["Alice", "Bob"]
    assert data["notes"]["overview"].startswith("Kickoff")
    assert data["segments"][1]["words"][0]["t"] == "I"
    assert data["transcript_version"]["id"] == ids["version"]

    srt = bodies["srt"].decode()
    assert srt.startswith("1\n00:00:00,000 --> ")
    # Cue text longer than one subtitle line is wrapped onto two lines.
    assert "Bob: I will send the budget proposal by Friday." in srt.replace("\n", " ")
    assert srt.count(" --> ") >= 4  # the 15 s turn is split into several cues
    vtt = bodies["vtt"].decode()
    assert vtt.startswith("WEBVTT")
    assert "00:00:04.500 --> " in vtt

    document = Document(io.BytesIO(bodies["docx"]))
    paragraphs = [p.text for p in document.paragraphs]
    assert paragraphs[0] == "Kickoff: Ünïcode & co"
    assert "Meeting notes" in paragraphs
    assert any(p.startswith("[00:04] Bob: I will send") for p in paragraphs)
    assert bodies["pdf"].startswith(b"%PDF")

    # notes=false drops the notes; an older version can be exported explicitly.
    plain = (await client.get(base, params={"format": "txt", "notes": "false"})).text
    assert "MEETING NOTES" not in plain and "TRANSCRIPT" in plain
    old = await client.get(base, params={"format": "txt", "version": ids["old_version"]})
    assert old.status_code == 200 and "zebracorn" in old.text
    assert (await client.get(base, params={"format": "txt", "version": "nope"})).status_code == 404
    assert (await client.get(base, params={"format": "xls"})).status_code == 422

    # Access control: the member cannot export a team-B meeting; anonymous requests are refused.
    hidden_res = await client.get(
        f"/api/v1/meetings/{hidden['meeting']}/export",
        params={"format": "txt"},
        headers=env["member_headers"],
    )
    assert hidden_res.status_code == 404
    member_ok = await client.get(base, params={"format": "srt"}, headers=env["member_headers"])
    assert member_ok.status_code == 200
    auth = client.headers.pop("Authorization")
    assert (await client.get(base, params={"format": "txt"})).status_code == 401
    client.headers["Authorization"] = auth

    # A meeting with neither transcript nor notes has nothing to export.
    async with get_session_factory()() as session:
        org_id = await session.scalar(select(User.org_id).where(User.id == admin))
        empty = Meeting(org_id=org_id, owner_user_id=admin, title="Empty", status="uploaded")
        session.add(empty)
        await session.commit()
        empty_id = empty.id
    res = await client.get(f"/api/v1/meetings/{empty_id}/export", params={"format": "pdf"})
    assert res.status_code == 404

    # Every successful export is audited with format and size.
    async with get_session_factory()() as session:
        rows = (
            await session.scalars(
                select(AuditLog)
                .where(AuditLog.action == "meeting.exported")
                .order_by(AuditLog.created_at)
            )
        ).all()
    assert len(rows) == 6 + 2 + 1  # six formats, notes=false, old version, member srt
    assert [r.meta["format"] for r in rows[:6]] == list(expected_types)
    assert all(r.target_id == ids["meeting"] for r in rows)
    assert rows[0].meta["notes"] is True and rows[6].meta["notes"] is False
    assert rows[7].meta["version_id"] == ids["old_version"]
    assert rows[-1].actor_user_id == env["member_id"]


def _migration_0005() -> Any:
    path = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "0005_phase4_search.py"
    spec = importlib.util.spec_from_file_location("migration_0005_phase4_search", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_migration_backfill_matches_search_document(client: httpx.AsyncClient) -> None:
    """The 0005 backfill (run on the dev database's Phase 3 notes) must produce the same text as
    `refresh_meeting_search`, including the payload fallback when no action item rows exist."""
    from sqlalchemy import text

    env = await _setup(client)
    payload = {
        "overview": "Backfill overview about the aardvark program.",
        "key_points": ["First point", "Second point"],
        "decisions": [{"text": "Adopt the narwhal plan"}],
        "action_items": [{"text": "Payload-only okapi task"}],
        "questions": [{"question": "Who owns the quokka budget?", "answer": None}],
        "topics": [{"title": "Pangolin roadmap", "summary": "", "start_s": 0.0}],
        "keywords": ["axolotl", "ibex"],
    }
    with_rows = await _seed(
        owner_id=env["admin_id"],
        team_id=env["team_a"],
        title="Backfill with rows",
        lines=[(0.0, 2.0, "S0", "Hello there.")],
        notes=payload,
        action_items=["Row item one", "Row item two"],
    )
    payload_only = await _seed(
        owner_id=env["admin_id"],
        team_id=env["team_a"],
        title="Backfill payload items",
        lines=[(0.0, 2.0, "S0", "Hello again.")],
        notes=payload,
    )
    sql = _migration_0005().BACKFILL_NOTES_SQL
    select_notes = text("SELECT search_notes FROM meetings WHERE id = :id")
    async with get_session_factory()() as session:
        expected = {
            mid: await session.scalar(select_notes, {"id": mid})
            for mid in (with_rows["meeting"], payload_only["meeting"])
        }
        await session.execute(text("UPDATE meetings SET search_notes = ''"))
        await session.execute(text(sql))
        got = {mid: await session.scalar(select_notes, {"id": mid}) for mid in expected}
        await session.commit()
    assert got == expected
    assert "Row item two" in got[with_rows["meeting"]]
    assert "okapi" not in got[with_rows["meeting"]]  # rows win over the payload list
    assert "Payload-only okapi task" in got[payload_only["meeting"]]
    for word in ("aardvark", "narwhal", "quokka", "pangolin", "axolotl"):
        res = await client.get("/api/v1/search", params={"q": word})
        assert res.json()["total_meetings"] == 2, (word, res.text)


VOCAB_SEED = 1234


async def test_search_latency_on_seeded_dataset(client: httpx.AsyncClient) -> None:
    """100 meetings x 200 segments (20,000 segments). Records latency; the < 1 s target is
    asserted loosely here (CI machines vary) and the measured numbers are printed."""
    env = await _setup(client)
    rng = random.Random(VOCAB_SEED)
    vocab = [
        "".join(rng.choices("abcdefghijklmnopqrstuvwxyz", k=rng.randint(4, 9))) for _ in range(3000)
    ]
    common = ["project", "budget", "deadline", "customer", "release", "design", "review"]
    t0 = time.perf_counter()
    async with get_session_factory()() as session:
        org_id = await session.scalar(select(User.org_id).where(User.id == env["admin_id"]))
        meeting_rows, version_rows, speaker_rows, segment_rows = [], [], [], []
        for m in range(100):
            mid, vid = new_id(), new_id()
            meeting_rows.append(
                {
                    "id": mid,
                    "org_id": org_id,
                    "team_id": env["team_a"],
                    "owner_user_id": env["admin_id"],
                    "title": f"Meeting {m} {rng.choice(vocab)}",
                    "starts_at": BASE_DAY - timedelta(days=m),
                    "duration_s": 1800.0,
                    "platform": rng.choice(["meet", "teams", "zoom"]),
                    "source": "upload",
                    "visibility": "team",
                    "status": "ready",
                    "language": "en",
                    "external_ref": {},
                    "meta": {},
                }
            )
            version_rows.append(
                {
                    "id": vid,
                    "meeting_id": mid,
                    "kind": "asr_raw",
                    "is_current": True,
                    "config": {},
                    "stats": {},
                }
            )
            for k, name in enumerate(("Alice", "Bob")):
                speaker_rows.append(
                    {
                        "id": new_id(),
                        "meeting_id": mid,
                        "key": f"S{k}",
                        "display_name": name,
                        "source": "diarization",
                        "color_index": k,
                        "order_index": k,
                        "talk_time_s": 0.0,
                        "word_count": 0,
                        "segment_count": 0,
                    }
                )
            for i in range(200):
                words = [rng.choice(vocab) for _ in range(rng.randint(8, 20))]
                if rng.random() < 0.08:
                    words.insert(rng.randrange(len(words)), rng.choice(common))
                if rng.random() < 0.01:
                    words += ["quarterly", "budget", "proposal"]
                segment_rows.append(
                    {
                        "id": new_id(),
                        "version_id": vid,
                        "idx": i,
                        "start_s": i * 9.0,
                        "end_s": i * 9.0 + 8.5,
                        "text": " ".join(words) + ".",
                        "speaker_key": f"S{i % 2}",
                        "has_overlap": False,
                    }
                )
        await session.execute(insert(Meeting), meeting_rows)
        await session.execute(insert(TranscriptVersion), version_rows)
        await session.execute(insert(MeetingSpeaker), speaker_rows)
        for start in range(0, len(segment_rows), 5000):
            await session.execute(insert(TranscriptSegment), segment_rows[start : start + 5000])
        await session.commit()
    seed_s = time.perf_counter() - t0
    async with get_session_factory()() as session:
        from sqlalchemy import text

        await session.execute(text("ANALYZE transcript_segments"))
        await session.execute(text("ANALYZE meetings"))
        await session.execute(text("ANALYZE transcript_versions"))
        await session.commit()

    cases: list[tuple[str, dict[str, str], dict[str, str] | None]] = [
        ("common word (admin)", {"q": "budget"}, None),
        ("common word (member)", {"q": "budget"}, env["member_headers"]),
        ("phrase", {"q": '"quarterly budget proposal"'}, None),
        ("or + speaker filter", {"q": "deadline or release", "speaker": "Bob"}, None),
        ("rare word", {"q": vocab[17]}, env["member_headers"]),
        ("platform + dates", {"q": "customer", "platform": "zoom", "from": "2026-09-01"}, None),
    ]
    report: list[str] = []
    worst = 0.0
    for label, params, headers in cases:
        wall: list[float] = []
        server: list[float] = []
        for _ in range(5):
            began = time.perf_counter()
            res = await client.get("/api/v1/search", params=params, headers=headers)
            wall.append((time.perf_counter() - began) * 1000)
            assert res.status_code == 200, res.text
            server.append(res.json()["took_ms"])
        body = res.json()
        worst = max(worst, max(wall[1:]))
        report.append(
            f"{label}: meetings={body['total_meetings']} segments={body['total_segments']} "
            f"server median={statistics.median(server):.1f} ms, "
            f"request median={statistics.median(wall):.1f} ms max(warm)={max(wall[1:]):.1f} ms"
        )
        if label.startswith("common"):
            assert body["total_meetings"] > 50 and body["items"][0]["segments"]
    print(f"\nseeded 100 meetings x 200 segments in {seed_s:.1f} s")  # noqa: T201
    print("\n".join(report))  # noqa: T201
    assert worst < 5000, f"search too slow: {worst:.0f} ms"
