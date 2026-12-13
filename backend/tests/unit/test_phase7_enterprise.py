"""Phase 7 pure logic: API key format, ICS expansion, SSRF guard, OIDC token checks, metrics."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from joserfc import jwt as jose_jwt
from joserfc.jwk import RSAKey

from meetmind.auth import api_keys, oidc
from meetmind.calendar import fetch
from meetmind.calendar.ics import parse_occurrences
from meetmind.core.settings import get_settings
from meetmind.db.models import Organization
from meetmind.retention.service import org_retention_days
from meetmind.usage.service import _line

# --- API keys ---------------------------------------------------------------------------------


def test_api_key_roundtrip_and_hash() -> None:
    prefix, key = api_keys.generate_api_key()
    assert key.startswith(f"mm_{prefix}_")
    assert api_keys.parse_api_key(key) == (prefix, key.split("_", 2)[2])
    digest = api_keys.hash_api_key(key)
    assert len(digest) == 64 and digest == api_keys.hash_api_key(key)
    assert digest != api_keys.hash_api_key(key + "x")
    # The secret part may itself contain underscores (token_urlsafe alphabet).
    assert api_keys.parse_api_key("mm_abcdefgh_a_b-c_" + "x" * 30) is not None


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "mm_",
        "mm_short_" + "x" * 30,
        "mm_ABCDEFGH_" + "x" * 30,
        "mm_abcdefgh_tooshort",
        "x" * 40,
    ],
)
def test_api_key_rejects_malformed(bad: str) -> None:
    assert api_keys.parse_api_key(bad) is None


def test_api_key_scope() -> None:
    assert api_keys.scope_allows("read", "GET")
    assert api_keys.scope_allows("read", "head")
    assert not api_keys.scope_allows("read", "POST")
    assert not api_keys.scope_allows("read", "DELETE")
    assert api_keys.scope_allows("write", "PATCH")


# --- ICS --------------------------------------------------------------------------------------

ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//EN
X-WR-TIMEZONE:Europe/Berlin
BEGIN:VEVENT
UID:standup-1@example.com
SUMMARY:Daily standup
DTSTART;TZID=Europe/Berlin:20261214T090000
DTEND;TZID=Europe/Berlin:20261214T091500
RRULE:FREQ=DAILY;COUNT=5
DESCRIPTION:Join: https://teams.microsoft.com/l/meetup-join/19%3ameeting_abc%40thread.v2/0?context=%7b%22Tid%22%3a%22t1%22%7d
END:VEVENT
BEGIN:VEVENT
UID:standup-1@example.com
RECURRENCE-ID;TZID=Europe/Berlin:20261215T090000
SUMMARY:Daily standup (moved)
DTSTART;TZID=Europe/Berlin:20261215T100000
DTEND;TZID=Europe/Berlin:20261215T101500
DESCRIPTION:Join: https://teams.microsoft.com/l/meetup-join/19%3ameeting_abc%40thread.v2/0
END:VEVENT
BEGIN:VEVENT
UID:review-2@example.com
SUMMARY:Design review
DTSTART:20261214T130000Z
DTEND:20261214T140000Z
LOCATION:https://meet.google.com/abc-defg-hij
END:VEVENT
BEGIN:VEVENT
UID:allday-3@example.com
SUMMARY:Holiday
DTSTART;VALUE=DATE:20261214
DTEND;VALUE=DATE:20261215
END:VEVENT
BEGIN:VEVENT
UID:floating-4@example.com
SUMMARY:Floating
DTSTART:20261214T150000
STATUS:CANCELLED
END:VEVENT
END:VCALENDAR
"""


def test_parse_occurrences_expands_recurrence_and_skips_all_day() -> None:
    start = datetime(2026, 12, 14, 0, 0, tzinfo=UTC)
    occ = parse_occurrences(ICS.encode(), start, start + timedelta(days=2))
    titles = [o.title for o in occ]
    assert "Holiday" not in titles
    standups = [o for o in occ if o.uid == "standup-1@example.com"]
    assert len(standups) == 2  # 14th and the moved 15th instance
    assert standups[0].starts_at == datetime(2026, 12, 14, 8, 0, tzinfo=UTC)  # 09:00 Berlin
    assert standups[1].title == "Daily standup (moved)"
    assert standups[1].starts_at == datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
    assert {s.recurrence_id for s in standups} == {"20261214T080000Z", "20261215T090000Z"}
    assert "teams.microsoft.com" in standups[0].link_text
    review = next(o for o in occ if o.uid == "review-2@example.com")
    assert review.recurrence_id == ""
    assert "meet.google.com" in review.link_text
    floating = next(o for o in occ if o.uid == "floating-4@example.com")
    assert floating.cancelled
    assert floating.starts_at == datetime(2026, 12, 14, 14, 0, tzinfo=UTC)  # X-WR-TIMEZONE
    assert floating.ends_at - floating.starts_at == timedelta(hours=1)


# --- SSRF guard -------------------------------------------------------------------------------


def test_normalize_ics_url() -> None:
    assert fetch.normalize_ics_url("webcal://example.com/cal.ics") == "https://example.com/cal.ics"
    with pytest.raises(fetch.CalendarFetchError):
        fetch.normalize_ics_url("file:///etc/passwd")
    with pytest.raises(fetch.CalendarFetchError):
        fetch.normalize_ics_url("https://user:pw@example.com/x.ics")


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/cal.ics",
        "http://10.1.2.3/cal.ics",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/cal.ics",
        "http://192.168.1.10/x.ics",
        "http://0.0.0.0/x.ics",
    ],
)
async def test_private_addresses_rejected(url: str) -> None:
    with pytest.raises(fetch.CalendarFetchError, match="private or local"):
        await fetch.check_public_host(url)


async def test_public_address_allowed() -> None:
    await fetch.check_public_host("https://8.8.8.8/cal.ics")


async def test_fetch_follows_redirect_and_caps_size(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/old.ics":
            return httpx.Response(302, headers={"location": "https://8.8.4.4/new.ics"})
        if request.url.path == "/big.ics":
            return httpx.Response(200, content=b"BEGIN:VCALENDAR\n" + b"x" * 2048)
        return httpx.Response(200, content=ICS.encode())

    monkeypatch.setattr(fetch, "_transport", httpx.MockTransport(handler))
    data = await fetch.fetch_ics("https://8.8.8.8/old.ics")
    assert data.startswith(b"BEGIN:VCALENDAR")
    monkeypatch.setattr(get_settings(), "calendar_max_ics_bytes", 1024)
    with pytest.raises(fetch.CalendarFetchError, match="larger"):
        await fetch.fetch_ics("https://8.8.8.8/big.ics")


async def test_fetch_rejects_redirect_to_private(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://127.0.0.1/admin"})

    monkeypatch.setattr(fetch, "_transport", httpx.MockTransport(handler))
    with pytest.raises(fetch.CalendarFetchError, match="private or local"):
        await fetch.fetch_ics("https://8.8.8.8/cal.ics")


# --- OIDC -------------------------------------------------------------------------------------

CLIENT_ID = "client-123.apps.example"


def _provider(pid: str = "google", tenant: str | None = None) -> oidc.ProviderConfig:
    return oidc.ProviderConfig(
        id=pid,
        name=pid.title(),
        client_id=CLIENT_ID,
        client_secret="secret",  # noqa: S106
        discovery_url=f"https://idp.test/{pid}/.well-known/openid-configuration",
        tenant=tenant,
    )


def _idp(key: RSAKey, issuer: str, pid: str = "google") -> httpx.MockTransport:
    public = key.as_dict(private=False)
    public["kid"] = "k1"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": issuer,
                    "authorization_endpoint": "https://idp.test/authorize",
                    "token_endpoint": "https://idp.test/token",
                    "jwks_uri": f"https://idp.test/{pid}/jwks",
                },
            )
        if request.url.path.endswith("/jwks"):
            return httpx.Response(200, json={"keys": [public]})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def _sign(key: RSAKey, claims: dict[str, Any]) -> str:
    return jose_jwt.encode({"alg": "RS256", "kid": "k1"}, claims, key)


def _claims(issuer: str, **extra: Any) -> dict[str, Any]:
    now = int(time.time())
    base = {
        "iss": issuer,
        "aud": CLIENT_ID,
        "sub": "user-1",
        "iat": now,
        "exp": now + 300,
        "nonce": "n-1",
        "email": "Admin@Example.com",
        "email_verified": True,
        "name": "Admin",
    }
    base.update(extra)
    return base


async def test_verify_id_token_checks_signature_and_claims(monkeypatch: pytest.MonkeyPatch) -> None:
    key = RSAKey.generate_key(2048)
    issuer = "https://accounts.google.com"
    monkeypatch.setattr(oidc, "_transport", _idp(key, issuer))
    monkeypatch.setattr(oidc, "_cache", {})
    provider = _provider()
    claims = await oidc.verify_id_token(provider, _sign(key, _claims(issuer)), "n-1")
    assert claims["sub"] == "user-1"
    identity = oidc.identity_from_claims(provider, claims)
    assert identity.email == "admin@example.com"

    for bad, label in [
        (_claims(issuer, nonce="other"), "nonce"),
        (_claims(issuer, aud="someone-else"), "audience"),
        (_claims("https://evil.example"), "issuer"),
        (_claims(issuer, exp=int(time.time()) - 3600), "expired"),
    ]:
        with pytest.raises(oidc.OidcError) as err:
            await oidc.verify_id_token(provider, _sign(key, bad), "n-1")
        assert err.value.code == "token_invalid", label

    other_key = RSAKey.generate_key(2048)
    with pytest.raises(oidc.OidcError, match="signature"):
        await oidc.verify_id_token(provider, _sign(other_key, _claims(issuer)), "n-1")


async def test_microsoft_tenant_issuer_template(monkeypatch: pytest.MonkeyPatch) -> None:
    key = RSAKey.generate_key(2048)
    template = "https://login.microsoftonline.com/{tenantid}/v2.0"
    tid = "11111111-2222-3333-4444-555555555555"
    monkeypatch.setattr(oidc, "_transport", _idp(key, template, "microsoft"))
    monkeypatch.setattr(oidc, "_cache", {})
    provider = _provider("microsoft", tenant="organizations")
    issuer = template.replace("{tenantid}", tid)
    token = _sign(key, _claims(issuer, tid=tid, email_verified=None, xms_edov=True))
    claims = await oidc.verify_id_token(provider, token, "n-1")
    assert oidc.identity_from_claims(provider, claims).email == "admin@example.com"
    # Issuer of another tenant than the one in `tid` is rejected.
    wrong = _sign(key, _claims(template.replace("{tenantid}", "9" * 8 + tid[8:]), tid=tid))
    with pytest.raises(oidc.OidcError):
        await oidc.verify_id_token(provider, wrong, "n-1")


def test_microsoft_email_trust_rules() -> None:
    tid = "11111111-2222-3333-4444-555555555555"
    multi = _provider("microsoft", tenant="organizations")
    claims = {"iss": "x", "sub": "s", "tid": tid, "preferred_username": "a@corp.com"}
    with pytest.raises(oidc.OidcError) as err:
        oidc.identity_from_claims(multi, claims)  # unverified email on a multi-tenant app
    assert err.value.code == "email_unverified"
    single = _provider("microsoft", tenant=tid)
    assert oidc.identity_from_claims(single, claims).email == "a@corp.com"
    personal = {**claims, "tid": "9188040d-6c67-4c5b-b112-36a304b66dad", "xms_edov": True}
    with pytest.raises(oidc.OidcError) as err:
        oidc.identity_from_claims(multi, personal)
    assert err.value.code == "account_not_allowed"


def test_allowed_domains(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "oidc_allowed_domains", ["flowiq.global"])
    claims = {"iss": "x", "sub": "s", "email": "a@other.com", "email_verified": True}
    with pytest.raises(oidc.OidcError) as err:
        oidc.identity_from_claims(_provider(), claims)
    assert err.value.code == "domain_not_allowed"
    ok = {**claims, "email": "a@FlowIQ.global"}
    assert oidc.identity_from_claims(_provider(), ok).email == "a@flowiq.global"


def test_safe_next_and_state_cookie() -> None:
    assert oidc.safe_next("/meetings/1?t=5") == "/meetings/1?t=5"
    for bad in (
        "https://evil.example",
        "//evil.example",
        "/\\evil",
        "/\t/evil.example",
        "/\n/evil.example",
        None,
        "",
    ):
        assert oidc.safe_next(bad) == "/"
    with pytest.raises(oidc.OidcError):
        oidc.read_state_cookie(None, "google", "s")
    with pytest.raises(oidc.OidcError):
        oidc.read_state_cookie("not-a-jwt", "google", "s")


async def test_build_start_uses_pkce(monkeypatch: pytest.MonkeyPatch) -> None:
    key = RSAKey.generate_key(2048)
    monkeypatch.setattr(oidc, "_transport", _idp(key, "https://accounts.google.com"))
    monkeypatch.setattr(oidc, "_cache", {})
    url, cookie = await oidc.build_start(_provider(), "/meetings")
    params = dict(httpx.URL(url).params)
    assert params["code_challenge_method"] == "S256"
    assert params["response_type"] == "code"
    state = oidc.read_state_cookie(cookie, "google", params["state"])
    assert state["n"] == params["nonce"] and state["r"] == "/meetings"
    from authlib.oauth2.rfc7636 import create_s256_code_challenge

    assert create_s256_code_challenge(state["v"]) == params["code_challenge"]
    with pytest.raises(oidc.OidcError):
        oidc.read_state_cookie(cookie, "microsoft", params["state"])
    with pytest.raises(oidc.OidcError):
        oidc.read_state_cookie(cookie, "google", "tampered")


# --- Misc -------------------------------------------------------------------------------------


def test_prometheus_line_escaping() -> None:
    assert _line("m", 3) == "m 3"
    assert _line("m", 1.5, {"b": 'x"y', "a": "1"}) == 'm{a="1",b="x\\"y"} 1.5'


def test_org_retention_days() -> None:
    org = Organization(name="o", slug="o", settings={"retention_days": None})
    assert org_retention_days(org) is None
    org.settings = {"retention_days": 30}
    assert org_retention_days(org) == 30
    org.settings = {"retention_days": "0"}
    assert org_retention_days(org) is None
    org.settings = json.loads('{"retention_days": "bad"}')
    assert org_retention_days(org) is None
