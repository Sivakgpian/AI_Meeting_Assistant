"""Meeting-link detection and normalisation (Phase 5 contract `detect_meeting_url`)."""

from __future__ import annotations

import re
from urllib.parse import quote

import pytest

from meetmind.capture.hints import pair_speech_events
from meetmind.capture.urls import detect_meeting_url

TEAMS_THREAD = "19:meeting_NjQ5ZTY4ZmYtYjM0Ny00ZjUx@thread.v2"
TEAMS_CONTEXT = (
    '{"Tid":"72f988bf-86f1-41af-91ab-2d7cd011db47","Oid":"a1b2c3d4-0000-1111-2222-333344445555"}'
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Join: https://meet.google.com/abc-defg-hij",
            ("meet", "https://meet.google.com/abc-defg-hij"),
        ),
        (
            "HTTPS://MEET.GOOGLE.COM/ABC-DEFG-HIJ?authuser=1&hs=122",
            ("meet", "https://meet.google.com/abc-defg-hij"),
        ),
        ("meet.google.com/abc-defg-hij (bare)", ("meet", "https://meet.google.com/abc-defg-hij")),
        ("https://meet.google.com/abcdefghij", ("meet", "https://meet.google.com/abc-defg-hij")),
        (
            "https://zoom.us/j/84315220467?pwd=9M1SQg2Pu2l0cB078uz6AHeWelSK19.1",
            ("zoom", "https://zoom.us/j/84315220467?pwd=9M1SQg2Pu2l0cB078uz6AHeWelSK19.1"),
        ),
        (
            "https://us05web.zoom.us/j/84315220467?pwd=abc",
            ("zoom", "https://zoom.us/j/84315220467?pwd=abc"),
        ),
        (
            "https://acme.zoom.us/j/84315220467?pwd=abc&from=addon",
            ("zoom", "https://zoom.us/j/84315220467?pwd=abc"),
        ),
        ("https://zoom.us/wc/join/84315220467", ("zoom", "https://zoom.us/j/84315220467")),
        ("https://zoom.us/my/Jane.Doe", ("zoom", "https://zoom.us/my/jane.doe")),
        ("https://agency.zoomgov.com/j/1612345678", ("zoom", "https://zoomgov.com/j/1612345678")),
        (
            "https://teams.live.com/meet/9876543210123?p=AbCdEf",
            ("teams", "https://teams.live.com/meet/9876543210123?p=AbCdEf"),
        ),
        (
            "https://teams.microsoft.com/meet/41234567890123?p=XyZ12",
            ("teams", "https://teams.microsoft.com/meet/41234567890123?p=XyZ12"),
        ),
    ],
)
def test_detects_and_normalises(text: str, expected: tuple[str, str]) -> None:
    assert detect_meeting_url(text) == expected


def test_teams_meetup_join_encodings_dedupe() -> None:
    lower_hex = re.sub(r"%[0-9A-F]{2}", lambda m: m.group(0).lower(), quote(TEAMS_THREAD, safe=""))
    encoded = (
        "https://teams.microsoft.com/l/meetup-join/"
        + lower_hex
        + "/0?context="
        + quote(TEAMS_CONTEXT, safe="")
    )
    upper = (
        "https://Teams.Microsoft.com/l/meetup-join/"
        + quote(TEAMS_THREAD, safe="")
        + "/0?context="
        + quote(TEAMS_CONTEXT.replace(",", ", "), safe="")
    )
    a = detect_meeting_url(f"Click here to join the meeting <{encoded}>")
    b = detect_meeting_url(upper)
    assert a is not None and b is not None
    assert a == b
    platform, url = a
    assert platform == "teams"
    assert url.startswith("https://teams.microsoft.com/l/meetup-join/19%3Ameeting_")
    assert "context=" in url and "72f988bf" in url


def test_unwraps_outlook_safelinks_and_google_redirects() -> None:
    target = "https://zoom.us/j/84315220467?pwd=abc"
    safelink = (
        "https://nam12.safelinks.protection.outlook.com/?url="
        + quote(target, safe="")
        + "&data=05%7C02&reserved=0"
    )
    google = "https://www.google.com/url?q=" + quote(target, safe="") + "&sa=D"
    assert detect_meeting_url(safelink) == ("zoom", target)
    assert detect_meeting_url(google) == ("zoom", target)


def test_first_supported_link_wins_and_html_entities() -> None:
    text = (
        "Agenda at https://example.com/doc. Join https://zoom.us/j/111222333?pwd=a&amp;uname=x "
        "or https://meet.google.com/abc-defg-hij."
    )
    assert detect_meeting_url(text) == ("zoom", "https://zoom.us/j/111222333?pwd=a")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "no links here",
        "https://example.com/meet.google.com/abc-defg-hij",
        "https://meet.google.com/landing",
        "https://zoom.us/pricing",
        "https://teams.microsoft.com/l/channel/19%3aabc/General",
        "https://notzoom.us.example.com/j/123456789",
        "https://evil-meet.google.com.attacker.io/abc-defg-hij",
    ],
)
def test_rejects_non_meeting_links(text: str) -> None:
    assert detect_meeting_url(text) is None


def test_trailing_punctuation_is_stripped() -> None:
    assert detect_meeting_url("(https://meet.google.com/abc-defg-hij).") == (
        "meet",
        "https://meet.google.com/abc-defg-hij",
    )


def test_speech_events_pair_into_intervals() -> None:
    events = [
        ("p1", "u1", "Alice", "speech_start", 1.0),
        ("p2", "u2", "Bob", "speech_start", 2.0),
        ("p1", "u1", "Alice", "speech_stop", 3.5),
        ("p2", "u2", "Bob", "speech_stop", 4.0),
        ("p1", "u1", "Alice", "speech_start", 5.0),
        ("p1", "u1", "Alice", "speech_start", 6.0),  # missing stop: closed at next start
        ("p1", "u1", "Alice", "speech_stop", 7.0),
        ("p2", "u2", "Bob", "speech_stop", 8.0),  # stop without start: ignored
    ]
    hints = pair_speech_events(events)
    assert [(h.name, h.start_s, h.end_s) for h in hints] == [
        ("Alice", 1.0, 3.5),
        ("Bob", 2.0, 4.0),
        ("Alice", 5.0, 6.0),
        ("Alice", 6.0, 7.0),
    ]
