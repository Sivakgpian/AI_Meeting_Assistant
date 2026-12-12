"""End-to-end API tests for Phase 0: setup, login, refresh rotation, invites, teams, RBAC, audit."""

from __future__ import annotations

import httpx
import pytest

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("truncate_db")]

ADMIN = {
    "org_name": "FlowIQ",
    "email": "admin@example.com",
    "name": "Admin",
    "password": "AdminPassw0rd!",
}


async def _setup(client: httpx.AsyncClient) -> dict:
    res = await client.post("/api/v1/auth/setup", json=ADMIN)
    assert res.status_code == 200, res.text
    data = res.json()
    client.headers["Authorization"] = f"Bearer {data['access_token']}"
    return data


async def test_setup_then_locked(client: httpx.AsyncClient) -> None:
    status = await client.get("/api/v1/auth/setup")
    assert status.json()["needs_setup"] is True
    data = await _setup(client)
    assert data["user"]["is_org_admin"] is True
    assert "mm_refresh" in client.cookies
    status = await client.get("/api/v1/auth/setup")
    assert status.json()["needs_setup"] is False
    again = await client.post("/api/v1/auth/setup", json=ADMIN)
    assert again.status_code == 409
    # Public registration is disabled by default.
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": "x@example.com", "name": "X", "password": "SomePassw0rd!"},
    )
    assert reg.status_code == 403


async def test_login_me_refresh_logout(client: httpx.AsyncClient) -> None:
    await _setup(client)
    client.headers.pop("Authorization")
    bad = await client.post(
        "/api/v1/auth/login", json={"email": ADMIN["email"], "password": "nope"}
    )
    assert bad.status_code == 401
    ok = await client.post(
        "/api/v1/auth/login", json={"email": ADMIN["email"], "password": ADMIN["password"]}
    )
    assert ok.status_code == 200
    access = ok.json()["access_token"]
    first_refresh_cookie = client.cookies.get("mm_refresh")

    me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert me.status_code == 200
    assert me.json()["organization"]["name"] == "FlowIQ"

    # Refresh rotates the cookie; the old one is then rejected and nukes every session.
    refreshed = await client.post("/api/v1/auth/refresh")
    assert refreshed.status_code == 200
    second_cookie = client.cookies.get("mm_refresh")
    assert second_cookie and second_cookie != first_refresh_cookie

    client.cookies.clear()
    client.cookies.set("mm_refresh", first_refresh_cookie)
    reuse = await client.post("/api/v1/auth/refresh")
    assert reuse.status_code == 401
    client.cookies.clear()
    client.cookies.set("mm_refresh", second_cookie)
    after_reuse = await client.post("/api/v1/auth/refresh")
    assert after_reuse.status_code == 401

    missing_csrf = await client.post("/api/v1/auth/refresh", headers={"X-Requested-With": "nope"})
    assert missing_csrf.status_code == 403

    out = await client.post("/api/v1/auth/logout")
    assert out.status_code == 200


async def test_invites_teams_rbac_audit(client: httpx.AsyncClient) -> None:
    await _setup(client)
    team = await client.post("/api/v1/teams", json={"name": "Platform Team"})
    assert team.status_code == 201, team.text
    team_id = team.json()["id"]
    assert team.json()["slug"] == "platform-team"
    assert team.json()["my_role"] == "team_admin"

    invite = await client.post(
        "/api/v1/invites",
        json={"email": "member@example.com", "team_id": team_id, "team_role": "member"},
    )
    assert invite.status_code == 201, invite.text
    link = invite.json()["link"]
    token = link.rsplit("/", 1)[-1]

    preview = await client.get(f"/api/v1/auth/invites/{token}")
    assert preview.json()["team_name"] == "Platform Team"

    admin_auth = client.headers["Authorization"]
    client.headers.pop("Authorization")
    accepted = await client.post(
        f"/api/v1/auth/invites/{token}/accept",
        json={"name": "Member", "password": "MemberPassw0rd!"},
    )
    assert accepted.status_code == 200, accepted.text
    member_access = accepted.json()["access_token"]
    member_headers = {"Authorization": f"Bearer {member_access}"}
    assert accepted.json()["user"]["teams"][0]["role"] == "member"

    reused = await client.get(f"/api/v1/auth/invites/{token}")
    assert reused.status_code == 404

    # Member cannot create teams, invite org admins, or edit the team.
    assert (
        await client.post("/api/v1/teams", json={"name": "Nope"}, headers=member_headers)
    ).status_code == 403
    assert (
        await client.post(
            "/api/v1/invites",
            json={"email": "z@example.com", "is_org_admin": True},
            headers=member_headers,
        )
    ).status_code == 403
    assert (
        await client.patch(
            f"/api/v1/teams/{team_id}", json={"name": "Renamed"}, headers=member_headers
        )
    ).status_code == 403
    # But can read the team and its members.
    members = await client.get(f"/api/v1/teams/{team_id}/members", headers=member_headers)
    assert members.status_code == 200 and len(members.json()) == 2

    # Admin promotes the member to team admin, then the member can rename.
    client.headers["Authorization"] = admin_auth
    member_id = accepted.json()["user"]["id"]
    promoted = await client.patch(
        f"/api/v1/teams/{team_id}/members/{member_id}", json={"role": "team_admin"}
    )
    assert promoted.status_code == 200 and promoted.json()["role"] == "team_admin"
    renamed = await client.patch(
        f"/api/v1/teams/{team_id}", json={"name": "Renamed"}, headers=member_headers
    )
    assert renamed.status_code == 200 and renamed.json()["name"] == "Renamed"

    # Deactivating the member invalidates their access to new sessions.
    deactivated = await client.patch(f"/api/v1/users/{member_id}", json={"is_active": False})
    assert deactivated.status_code == 200
    assert (await client.get("/api/v1/auth/me", headers=member_headers)).status_code == 401
    promote_member = await client.patch(f"/api/v1/users/{member_id}", json={"is_org_admin": True})
    assert promote_member.status_code == 200 and promote_member.json()["is_org_admin"] is True
    me_id = (await client.get("/api/v1/auth/me")).json()["user"]["id"]
    assert (
        await client.patch(f"/api/v1/users/{me_id}", json={"is_active": False})
    ).status_code == 422

    audit = await client.get("/api/v1/audit")
    assert audit.status_code == 200
    actions = {row["action"] for row in audit.json()["items"]}
    assert {
        "setup.completed",
        "team.created",
        "invite.created",
        "invite.accepted",
        "user.updated",
    } <= actions
    assert (await client.get("/api/v1/audit", headers=member_headers)).status_code == 401


async def test_health(client: httpx.AsyncClient) -> None:
    res = await client.get("/api/v1/health/ready")
    assert res.status_code == 200
    assert res.json()["database"] == "ok"
    assert res.json()["redis"] == "ok"
