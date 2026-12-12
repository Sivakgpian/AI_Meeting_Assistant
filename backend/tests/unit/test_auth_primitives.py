from __future__ import annotations

import time

import pytest

from meetmind.auth.passwords import hash_password, validate_password_strength, verify_password
from meetmind.auth.service import normalize_email, slugify
from meetmind.auth.tokens import create_access_token, decode_access_token
from meetmind.core.crypto import decrypt_text, encrypt_text, hash_token, random_token
from meetmind.core.errors import AuthenticationError
from meetmind.core.ids import is_valid_id, new_id


def test_password_roundtrip() -> None:
    h = hash_password("correct horse battery staple 1")
    assert h.startswith("$argon2id$")
    assert verify_password(h, "correct horse battery staple 1")
    assert not verify_password(h, "wrong")
    assert not verify_password(None, "anything")
    assert not verify_password("not-a-hash", "anything")


@pytest.mark.parametrize(
    ("password", "ok"),
    [
        ("short", False),
        ("alllowercaseletters", False),
        ("lowercase with 1 digit", True),
        ("MixedCaseLongEnough", True),
    ],
)
def test_password_strength(password: str, ok: bool) -> None:
    assert (validate_password_strength(password) is None) is ok


def test_access_token_roundtrip() -> None:
    token, expires_in = create_access_token("user1", "org1", True)
    assert expires_in > 0
    claims = decode_access_token(token)
    assert claims.user_id == "user1"
    assert claims.org_id == "org1"
    assert claims.is_org_admin is True
    assert claims.expires_at > int(time.time())


def test_access_token_tampered() -> None:
    token, _ = create_access_token("user1", "org1", False)
    with pytest.raises(AuthenticationError):
        decode_access_token(token[:-3] + "abc")
    with pytest.raises(AuthenticationError):
        decode_access_token("not.a.jwt")


def test_crypto_helpers() -> None:
    secret = "calendar-oauth-refresh-token"
    assert decrypt_text(encrypt_text(secret)) == secret
    t1, t2 = random_token(), random_token()
    assert t1 != t2 and len(t1) >= 40
    assert hash_token(t1) != hash_token(t2)
    assert len(hash_token(t1)) == 64


def test_ids() -> None:
    a, b = new_id(), new_id()
    assert len(a) == 26 and is_valid_id(a)
    assert a < b or a == b  # ULIDs are time-sortable (same ms may tie)
    assert not is_valid_id("nope")


def test_slug_and_email() -> None:
    assert slugify("FlowIQ Global, Inc.") == "flowiq-global-inc"
    assert slugify("!!!") == "org"
    assert normalize_email("  Siva.Korra@Example.COM ") == "siva.korra@example.com"
