"""Attendee webhook signatures.

Attendee signs the canonical JSON of the payload (sorted keys, no whitespace, UTF-8, non-ASCII
kept) with HMAC-SHA256, keyed by the base64-decoded project webhook secret, and sends the
base64 digest in `X-Webhook-Signature` (docs.attendee.dev/guides/webhooks; source:
bots/webhook_utils.py `sign_payload`). The body itself is sent with `requests.post(json=...)`,
which uses different whitespace, so the signature must be checked against the re-canonicalised
payload, never against the raw bytes.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
from typing import Any

from meetmind.core.errors import AuthenticationError, ValidationError

SIGNATURE_HEADER = "X-Webhook-Signature"


class WebhookSecretError(ValidationError):
    code = "webhook_secret_invalid"


def decode_secret(secret: str) -> bytes:
    try:
        key = base64.b64decode(secret.strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise WebhookSecretError(
            "MM_ATTENDEE_WEBHOOK_SECRET is not valid base64 (copy it from Attendee: Settings -> "
            "Webhooks)"
        ) from exc
    if not key:
        raise WebhookSecretError("MM_ATTENDEE_WEBHOOK_SECRET is empty")
    return key


def canonical_json(payload: Any) -> bytes:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )


def sign_payload(payload: Any, secret: str) -> str:
    digest = hmac.new(decode_secret(secret), canonical_json(payload), hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def verify_webhook(body: bytes, signature: str | None, secret: str) -> dict[str, Any]:
    """Parse and authenticate a webhook body. Raises AuthenticationError on any mismatch."""
    if not signature:
        raise AuthenticationError("Missing webhook signature")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise AuthenticationError("Webhook body is not valid JSON") from exc
    expected = sign_payload(payload, secret)
    if not hmac.compare_digest(expected.encode("ascii"), signature.strip().encode("utf-8")):
        raise AuthenticationError("Invalid webhook signature")
    if not isinstance(payload, dict):
        raise AuthenticationError("Webhook payload must be a JSON object")
    return payload
