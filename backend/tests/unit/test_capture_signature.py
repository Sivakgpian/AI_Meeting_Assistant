"""Attendee webhook signature verification (HMAC-SHA256 over canonical JSON, base64)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets

import pytest

from meetmind.capture.signatures import WebhookSecretError, sign_payload, verify_webhook
from meetmind.core.errors import AuthenticationError

SECRET = base64.b64encode(secrets.token_bytes(32)).decode()
PAYLOAD = {
    "idempotency_key": "6f1c1c0e-6bb4-4d0e-8f3f-1d2c3b4a5e6f",
    "bot_id": "bot_3hfP0PXEsNinIZmh",
    "bot_metadata": {"meetmind_bot_session_id": "01J0000000000000000000000"},
    "trigger": "bot.state_change",
    "data": {
        "new_state": "ended",
        "old_state": "post_processing",
        "created_at": "2026-12-13T14:30:45.123456Z",
        "event_type": "post_processing_completed",
        "event_sub_type": None,
        "event_metadata": {"note": "Zoë – ünïcode"},
    },
}


def attendee_reference_signature(payload: dict, secret_b64: str) -> str:
    """Verbatim algorithm from Attendee (bots/webhook_utils.py + docs guides/webhooks)."""
    payload_json = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    secret_decoded = base64.b64decode(secret_b64)
    signature = hmac.new(secret_decoded, payload_json.encode("utf-8"), hashlib.sha256).digest()
    return base64.b64encode(signature).decode("utf-8")


def requests_style_body(payload: dict) -> bytes:
    """Attendee posts with requests(json=...): default separators and ASCII escapes."""
    return json.dumps(payload).encode("utf-8")


def test_matches_attendee_reference() -> None:
    assert sign_payload(PAYLOAD, SECRET) == attendee_reference_signature(PAYLOAD, SECRET)


def test_accepts_valid_signature_on_differently_formatted_body() -> None:
    body = requests_style_body(PAYLOAD)
    signature = attendee_reference_signature(PAYLOAD, SECRET)
    assert verify_webhook(body, signature, SECRET) == PAYLOAD


@pytest.mark.parametrize("signature", [None, "", "not-a-signature"])
def test_rejects_missing_or_garbage_signature(signature: str | None) -> None:
    with pytest.raises(AuthenticationError):
        verify_webhook(requests_style_body(PAYLOAD), signature, SECRET)


def test_rejects_tampered_body_and_wrong_secret() -> None:
    signature = attendee_reference_signature(PAYLOAD, SECRET)
    tampered = {**PAYLOAD, "bot_id": "bot_someoneElse"}
    with pytest.raises(AuthenticationError):
        verify_webhook(requests_style_body(tampered), signature, SECRET)
    other_secret = base64.b64encode(secrets.token_bytes(32)).decode()
    with pytest.raises(AuthenticationError):
        verify_webhook(requests_style_body(PAYLOAD), signature, other_secret)


def test_rejects_non_json_body() -> None:
    with pytest.raises(AuthenticationError):
        verify_webhook(b"not json", "x", SECRET)


def test_invalid_secret_is_a_configuration_error() -> None:
    with pytest.raises(WebhookSecretError):
        sign_payload(PAYLOAD, "not base64 !!!")
