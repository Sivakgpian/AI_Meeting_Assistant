"""Signed, expiring links for streaming audio through the API without a bearer header
(the <audio> element cannot send Authorization)."""

from __future__ import annotations

import hashlib
import hmac
import time

from meetmind.core.errors import AuthenticationError
from meetmind.core.settings import get_settings


def _mac(recording_id: str, exp: int) -> str:
    key = hashlib.sha256(f"audio:{get_settings().secret_key}".encode()).digest()
    return hmac.new(key, f"{recording_id}:{exp}".encode(), hashlib.sha256).hexdigest()[:40]


def sign_audio_link(meeting_id: str, recording_id: str, ttl_s: int) -> tuple[str, int]:
    exp = int(time.time()) + ttl_s
    sig = _mac(recording_id, exp)
    return f"/api/v1/meetings/{meeting_id}/audio/stream?rec={recording_id}&exp={exp}&sig={sig}", exp


def verify_audio_link(recording_id: str, exp: int, sig: str) -> None:
    if exp < int(time.time()):
        raise AuthenticationError("Audio link expired")
    if not hmac.compare_digest(_mac(recording_id, exp), sig):
        raise AuthenticationError("Invalid audio link")
