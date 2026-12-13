from __future__ import annotations

import time

import pytest

from meetmind.core.errors import AuthenticationError
from meetmind.meetings.audio_links import sign_audio_link, verify_audio_link


def test_sign_and_verify_roundtrip() -> None:
    url, exp = sign_audio_link("m1", "r1", 60)
    assert url.startswith("/api/v1/meetings/m1/audio/stream?rec=r1&exp=")
    sig = url.rsplit("sig=", 1)[1]
    verify_audio_link("r1", exp, sig)
    with pytest.raises(AuthenticationError):
        verify_audio_link("r2", exp, sig)
    with pytest.raises(AuthenticationError):
        verify_audio_link("r1", exp, sig[:-1] + ("0" if sig[-1] != "0" else "1"))


def test_expired_link_rejected() -> None:
    url, exp = sign_audio_link("m1", "r1", -1)
    sig = url.rsplit("sig=", 1)[1]
    assert exp < int(time.time())
    with pytest.raises(AuthenticationError):
        verify_audio_link("r1", exp, sig)
