"""Glossary end to end: API permissions (org vs team scope), CSV import, the `correct` stage
creating a `glossary_corrected` version, reuse by glossary fingerprint, and user edits never
being overwritten."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from meetmind.core.settings import get_settings
from meetmind.db.models import (
    AuditLog,
    Job,
    JobStatus,
    Meeting,
    MeetingStatus,
    TranscriptKind,
    TranscriptSegment,
    TranscriptVersion,
    TranscriptWord,
    User,
)
from meetmind.db.session import get_session_factory
from meetmind.pipeline.context import StageContext
from meetmind.pipeline.stage import StageSkipped
from meetmind.pipeline.stages.correct import CorrectStage
from meetmind.storage import get_storage

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("truncate_db")]

ADMIN = {
    "org_name": "FlowIQ",
    "email": "admin@example.com",
    "name": "Admin",
    "password": "AdminPassw0rd!",
}
LINES = [
    (0.0, 4.0, "SPEAKER_00", True, "We deploy the API on cooper netties clusters."),
    (4.5, 9.0, "SPEAKER_01", False, "The dashboards live in graphana and Power Point."),
    (9.5, 12.0, "SPEAKER_00", False, "kubernetes is fine."),
]


async def _seed_meeting(user_id: str, team_id: str | None = None) -> str:
    async with get_session_factory()() as session:
        org_id = await session.scalar(select(User.org_id).where(User.id == user_id))
        assert org_id
        meeting = Meeting(
            org_id=org_id,
            owner_user_id=user_id,
            team_id=team_id,
            title="Infra sync",
            duration_s=12.0,
            status=MeetingStatus.ready,
        )
        session.add(meeting)
        await session.flush()
        version = TranscriptVersion(
            meeting_id=meeting.id,
            kind=TranscriptKind.asr_raw,
            is_current=True,
            asr_backend="parakeet_onnx",
            asr_model="nemo-parakeet-tdt-0.6b-v3",
            config={"alignment": {"speakers": 2}},
            stats={"words": 0},
        )
        session.add(version)
        await session.flush()
        word_idx = 0
        for i, (start, end, key, overlap, text) in enumerate(LINES):
            seg = TranscriptSegment(
                version_id=version.id,
                idx=i,
                start_s=start,
                end_s=end,
                text=text,
                speaker_key=key,
                has_overlap=overlap,
                confidence=0.8,
            )
            session.add(seg)
            await session.flush()
            words = text.split()
            step = (end - start) / len(words)
            for j, w in enumerate(words):
                session.add(
                    TranscriptWord(
                        version_id=version.id,
                        segment_id=seg.id,
                        idx=word_idx,
                        start_s=round(start + j * step, 3),
                        end_s=round(start + (j + 1) * step, 3),
                        text=w,
                        confidence=0.7,
                    )
                )
                word_idx += 1
        await session.commit()
        return meeting.id


async def _run_correct(meeting_id: str) -> dict:
    async with get_session_factory()() as session:
        meeting = await session.get(Meeting, meeting_id)
        assert meeting is not None
        job = Job(org_id=meeting.org_id, meeting_id=meeting.id, status=JobStatus.succeeded)
        session.add(job)
        await session.flush()

        async def progress(pct: float, message: str | None = None) -> None:
            return None

        ctx = StageContext(
            job=job,
            meeting=meeting,
            settings=get_settings(),
            storage=get_storage(),
            session=session,
            work_dir=Path(get_settings().work_dir),
            progress=progress,
            device="cpu",
            device_reason="test",
        )
        stage = CorrectStage()
        try:
            metrics = await stage.run(ctx)
            metrics["reusable"] = await stage.outputs_present(ctx)
        finally:
            await session.commit()
        return metrics


async def _outputs_present(meeting_id: str) -> bool:
    async with get_session_factory()() as session:
        meeting = await session.get(Meeting, meeting_id)
        assert meeting is not None

        async def progress(pct: float, message: str | None = None) -> None:
            return None

        ctx = StageContext(
            job=Job(org_id=meeting.org_id, meeting_id=meeting.id),
            meeting=meeting,
            settings=get_settings(),
            storage=get_storage(),
            session=session,
            work_dir=Path(get_settings().work_dir),
            progress=progress,
            device="cpu",
            device_reason="test",
        )
        return await CorrectStage().outputs_present(ctx)


async def _invite_user(
    client: httpx.AsyncClient, admin: dict[str, str], email: str, team_id: str, role: str
) -> dict[str, str]:
    inv = await client.post(
        "/api/v1/invites",
        json={"email": email, "team_id": team_id, "team_role": role},
        headers=admin,
    )
    assert inv.status_code == 201, inv.text
    token = inv.json()["link"].rsplit("/", 1)[-1]
    acc = await client.post(
        f"/api/v1/auth/invites/{token}/accept",
        json={"name": email.split("@")[0], "password": "Passw0rd!xyz"},
    )
    assert acc.status_code == 200, acc.text
    return {"Authorization": f"Bearer {acc.json()['access_token']}"}


async def test_glossary_api_scopes_and_import(client: httpx.AsyncClient) -> None:
    res = await client.post("/api/v1/auth/setup", json=ADMIN)
    assert res.status_code == 200, res.text
    admin = {"Authorization": f"Bearer {res.json()['access_token']}"}
    team = (await client.post("/api/v1/teams", json={"name": "Platform"}, headers=admin)).json()
    other = (await client.post("/api/v1/teams", json={"name": "Sales"}, headers=admin)).json()
    lead = await _invite_user(client, admin, "lead@example.com", team["id"], "team_admin")
    member = await _invite_user(client, admin, "member@example.com", team["id"], "member")

    # Org admin adds an organisation-wide term; duplicates are refused case-insensitively.
    created = await client.post(
        "/api/v1/glossary",
        json={"term": " Kubernetes ", "aliases": ["cooper netties", "Cooper Netties", ""]},
        headers=admin,
    )
    assert created.status_code == 201, created.text
    k8s = created.json()
    assert k8s["term"] == "Kubernetes" and k8s["aliases"] == ["cooper netties"]
    assert k8s["team_id"] is None and k8s["can_edit"] is True
    dup = await client.post("/api/v1/glossary", json={"term": "kubernetes"}, headers=admin)
    assert dup.status_code == 409

    # Team admins edit their team only; members read but never edit.
    assert (
        await client.post("/api/v1/glossary", json={"term": "Grafana"}, headers=lead)
    ).status_code == 403
    team_term = await client.post(
        "/api/v1/glossary", json={"term": "Grafana", "team_id": team["id"]}, headers=lead
    )
    assert team_term.status_code == 201, team_term.text
    assert (
        await client.post(
            "/api/v1/glossary", json={"term": "Salesforce", "team_id": other["id"]}, headers=lead
        )
    ).status_code == 403
    assert (
        await client.post(
            "/api/v1/glossary", json={"term": "Jira", "team_id": team["id"]}, headers=member
        )
    ).status_code == 403
    assert (
        await client.patch(f"/api/v1/glossary/{k8s['id']}", json={"aliases": []}, headers=lead)
    ).status_code == 403

    listed = (await client.get("/api/v1/glossary", headers=member)).json()
    assert [t["term"] for t in listed["items"]] == ["Grafana", "Kubernetes"]
    assert all(not t["can_edit"] for t in listed["items"])
    assert listed["can_edit_org"] is False and listed["editable_team_ids"] == []
    lead_view = (await client.get("/api/v1/glossary", headers=lead)).json()
    assert lead_view["editable_team_ids"] == [team["id"]]
    assert {t["term"]: t["can_edit"] for t in lead_view["items"]} == {
        "Grafana": True,
        "Kubernetes": False,
    }
    org_only = (await client.get("/api/v1/glossary?scope=org", headers=member)).json()
    assert [t["term"] for t in org_only["items"]] == ["Kubernetes"]
    # A team term of a team the member does not belong to stays invisible.
    sales = await client.post(
        "/api/v1/glossary", json={"term": "Salesforce", "team_id": other["id"]}, headers=admin
    )
    assert sales.status_code == 201
    member_terms = (await client.get("/api/v1/glossary", headers=member)).json()["items"]
    assert "Salesforce" not in {t["term"] for t in member_terms}
    assert (
        await client.get(f"/api/v1/glossary?scope=team&team_id={other['id']}", headers=member)
    ).status_code == 403
    assert (
        await client.delete(f"/api/v1/glossary/{sales.json()['id']}", headers=member)
    ).status_code == 404

    # Edit: rename + aliases; the alias equal to the new spelling is dropped.
    patched = await client.patch(
        f"/api/v1/glossary/{team_term.json()['id']}",
        json={"aliases": ["graphana", "grafana", "Graph Ana"], "case_sensitive": False},
        headers=lead,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["aliases"] == ["graphana", "Graph Ana"]

    # CSV import merges aliases into existing terms and reports bad lines.
    imported = await client.post(
        "/api/v1/glossary/import",
        json={
            "csv": "term,aliases,case_sensitive\n"
            "Kubernetes,kuber nettis|cooper netties,\n"
            "PowerPoint,power point,false\n"
            "AWS,,true\n"
            "Oops,x,perhaps\n",
        },
        headers=admin,
    )
    assert imported.status_code == 200, imported.text
    body = imported.json()
    assert (body["created"], body["updated"], body["unchanged"]) == (2, 1, 0)
    assert len(body["errors"]) == 1 and "line 5" in body["errors"][0]
    assert (
        await client.post("/api/v1/glossary/import", json={"csv": "X,y"}, headers=lead)
    ).status_code == 403
    terms = {
        t["term"]: t for t in (await client.get("/api/v1/glossary", headers=admin)).json()["items"]
    }
    assert terms["Kubernetes"]["aliases"] == ["cooper netties", "kuber nettis"]
    assert terms["AWS"]["case_sensitive"] is True

    deleted = await client.delete(f"/api/v1/glossary/{terms['AWS']['id']}", headers=admin)
    assert deleted.status_code == 200

    async with get_session_factory()() as session:
        actions = set(
            (
                await session.scalars(
                    select(AuditLog.action).where(AuditLog.action.like("glossary.%"))
                )
            ).all()
        )
    assert actions == {
        "glossary.term_created",
        "glossary.term_updated",
        "glossary.term_deleted",
        "glossary.imported",
    }


async def test_correct_stage_versions_reuse_and_user_edits(client: httpx.AsyncClient) -> None:
    res = await client.post("/api/v1/auth/setup", json=ADMIN)
    admin = {"Authorization": f"Bearer {res.json()['access_token']}"}
    me = res.json()["user"]
    team = (await client.post("/api/v1/teams", json={"name": "Platform"}, headers=admin)).json()
    meeting_id = await _seed_meeting(me["id"], team["id"])

    # No terms yet: skipped, nothing written.
    with pytest.raises(StageSkipped) as excinfo:
        await _run_correct(meeting_id)
    assert "no glossary terms" in excinfo.value.reason

    for body in (
        {"term": "Kubernetes", "aliases": ["cooper netties"]},
        {"term": "PowerPoint"},
        {"term": "Grafana", "aliases": ["graphana"], "team_id": team["id"]},
    ):
        assert (await client.post("/api/v1/glossary", json=body, headers=admin)).status_code == 201

    metrics = await _run_correct(meeting_id)
    assert metrics["corrections"] == 4 and metrics["terms"] == 3
    assert metrics["by_method"] == {"alias": 2, "fuzzy": 1, "case": 1}
    assert metrics["reusable"] is True

    async with get_session_factory()() as session:
        versions = (
            await session.scalars(
                select(TranscriptVersion)
                .where(TranscriptVersion.meeting_id == meeting_id)
                .order_by(TranscriptVersion.created_at)
            )
        ).all()
        assert [v.kind for v in versions] == ["asr_raw", "glossary_corrected"]
        raw, corrected = versions
        assert corrected.is_current and not raw.is_current and corrected.parent_id == raw.id
        assert corrected.config["alignment"] == {"speakers": 2}  # alignment provenance kept
        log = corrected.config["glossary"]
        assert log["corrections_total"] == 4 and log["terms"] == 3
        first = log["corrections"][0]
        assert (first["term"], first["original"], first["segment_idx"]) == (
            "Kubernetes",
            "cooper netties",
            0,
        )
        segs = (
            await session.scalars(
                select(TranscriptSegment)
                .where(TranscriptSegment.version_id == corrected.id)
                .order_by(TranscriptSegment.idx)
            )
        ).all()
        assert [s.text for s in segs] == [
            "We deploy the API on Kubernetes clusters.",
            "The dashboards live in Grafana and PowerPoint.",
            "Kubernetes is fine.",
        ]
        assert [(s.speaker_key, s.has_overlap, s.idx) for s in segs] == [
            ("SPEAKER_00", True, 0),
            ("SPEAKER_01", False, 1),
            ("SPEAKER_00", False, 2),
        ]
        words = (
            await session.scalars(
                select(TranscriptWord)
                .where(TranscriptWord.version_id == corrected.id)
                .order_by(TranscriptWord.idx)
            )
        ).all()
        assert [w.idx for w in words] == list(range(len(words)))
        seg_of = {s.id: s.idx for s in segs}
        k8s = next(w for w in words if w.text == "Kubernetes")
        assert seg_of[k8s.segment_id] == 0
        raw_words = (
            await session.scalars(
                select(TranscriptWord)
                .where(TranscriptWord.version_id == raw.id)
                .order_by(TranscriptWord.idx)
            )
        ).all()
        cooper = next(w for w in raw_words if w.text == "cooper")
        netties = next(w for w in raw_words if w.text == "netties")
        assert (k8s.start_s, k8s.end_s) == (cooper.start_s, netties.end_s)
        assert len(raw_words) - len(words) == 2  # "cooper netties" and "Power Point" merged
        assert " ".join(w.text for w in raw_words).count("cooper") == 1  # parent untouched

    # The transcript API now serves the corrected version.
    transcript = (
        await client.get(f"/api/v1/meetings/{meeting_id}/transcript", headers=admin)
    ).json()
    assert "Kubernetes clusters." in transcript["segments"][0]["text"]

    # Unchanged glossary: reusable; a glossary change invalidates the stored correction.
    assert await _outputs_present(meeting_id) is True
    jira = await client.post("/api/v1/glossary", json={"term": "Jira"}, headers=admin)
    assert await _outputs_present(meeting_id) is False
    await client.delete(f"/api/v1/glossary/{jira.json()['id']}", headers=admin)
    assert await _outputs_present(meeting_id) is True

    # Re-running with the same glossary finds nothing more to do.
    with pytest.raises(StageSkipped) as again:
        await _run_correct(meeting_id)
    assert again.value.reason == "glossary corrections already applied"

    # A removed alias stops applying: the glossary is re-applied to the verbatim words, not on
    # top of the earlier correction.
    k8s_id = next(
        t["id"]
        for t in (await client.get("/api/v1/glossary", headers=admin)).json()["items"]
        if t["term"] == "Kubernetes"
    )
    assert (
        await client.patch(f"/api/v1/glossary/{k8s_id}", json={"aliases": []}, headers=admin)
    ).status_code == 200
    rerun = await _run_correct(meeting_id)
    assert rerun["corrections"] == 3 and rerun["parent_version_id"] == raw.id
    assert rerun["replaced_version_id"] == corrected.id
    transcript = (
        await client.get(f"/api/v1/meetings/{meeting_id}/transcript", headers=admin)
    ).json()
    assert transcript["segments"][0]["text"] == "We deploy the API on cooper netties clusters."
    assert transcript["segments"][2]["text"] == "Kubernetes is fine."

    # With no terms left, the verbatim version becomes current again.
    for item in (await client.get("/api/v1/glossary", headers=admin)).json()["items"]:
        await client.delete(f"/api/v1/glossary/{item['id']}", headers=admin)
    restored = await _run_correct(meeting_id)
    assert restored["restored_version_id"] == raw.id and restored["corrections"] == 0
    assert await _outputs_present(meeting_id) is False
    transcript = (
        await client.get(f"/api/v1/meetings/{meeting_id}/transcript", headers=admin)
    ).json()
    assert transcript["version"]["id"] == raw.id
    with pytest.raises(StageSkipped) as empty:
        await _run_correct(meeting_id)
    assert "no glossary terms" in empty.value.reason

    # A user edit becomes current: the stage never overwrites it.
    seg_id = (await client.get(f"/api/v1/meetings/{meeting_id}/transcript", headers=admin)).json()[
        "segments"
    ][2]["id"]
    edit = await client.patch(
        f"/api/v1/meetings/{meeting_id}/segments/{seg_id}",
        json={"text": "cooper netties is fine, says me."},
        headers=admin,
    )
    assert edit.status_code == 200, edit.text
    with pytest.raises(StageSkipped) as edited:
        await _run_correct(meeting_id)
    assert "user edit" in edited.value.reason
    assert await _outputs_present(meeting_id) is False
    async with get_session_factory()() as session:
        current = await session.scalar(
            select(TranscriptVersion).where(
                TranscriptVersion.meeting_id == meeting_id, TranscriptVersion.is_current.is_(True)
            )
        )
        assert current is not None and current.kind == TranscriptKind.user_edited
