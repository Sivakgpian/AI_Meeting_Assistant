#!/usr/bin/env python3
"""Attendee proof of concept (Phase 5, mandate E). Standalone: Python 3.10+ stdlib only, no
MeetMind imports, so it runs on any machine that can reach the Attendee server.

Creates a bot for a meeting URL (audio-only MP3, Attendee transcription off, speech events on),
polls it until it ends, downloads the recording, lists participants/speech events, and prints
timings for every step. Exit code 0 only when a non-empty recording was downloaded.

    export ATTENDEE_API_KEY=...            # Attendee dashboard -> API Keys
    python infra/attendee/poc/poc_bot.py --meeting-url https://meet.google.com/abc-defg-hij

    # Attendee stores into MeetMind's SeaweedFS (storage:8333 inside Docker); from the host:
    python infra/attendee/poc/poc_bot.py --meeting-url ... --download-base-url http://localhost:8333

Options for signed-in bots (accounts configured in the Attendee dashboard, see docs/CAPTURE.md):
    --google-login   google_meet_settings.use_login = true
    --teams-login    teams_settings.use_login = true
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

TERMINAL = {"ended", "fatal_error", "data_deleted"}


class Attendee:
    def __init__(self, base_url: str, api_key: str, timeout: float = 30.0) -> None:
        self.base = base_url.rstrip("/") + "/api/v1"
        self.headers = {
            "Authorization": f"Token {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        self.timeout = timeout

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        data = json.dumps(body).encode() if body is not None else None
        url = _http_only(self.base + path)
        req = urllib.request.Request(url, data=data, method=method, headers=self.headers)  # noqa: S310
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as res:  # noqa: S310
                raw = res.read()
                return res.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                return exc.code, json.loads(raw)
            except ValueError:
                return exc.code, raw.decode(errors="replace")

    def paginate(self, path: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        query = ""
        for _ in range(100):
            status, data = self.call("GET", path + query)
            if status != 200:
                print(f"  ! GET {path} -> {status}: {data}")
                return out
            if isinstance(data, list):
                return out + data
            out += data.get("results", [])
            nxt = data.get("next")
            if not nxt:
                return out
            cursor = urllib.parse.parse_qs(urllib.parse.urlsplit(nxt).query).get("cursor", [""])[0]
            query = "?" + urllib.parse.urlencode({"cursor": cursor})
        return out


def _http_only(url: str) -> str:
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise SystemExit(f"refusing non-http URL: {url}")
    return url


def stamp(t0: float) -> str:
    return f"[{time.monotonic() - t0:7.1f}s]"


def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument(
        "--attendee-url", default=os.environ.get("ATTENDEE_URL", "http://localhost:8001")
    )
    p.add_argument("--api-key", default=os.environ.get("ATTENDEE_API_KEY"))
    p.add_argument("--meeting-url", required=True)
    p.add_argument("--bot-name", default="MeetMind Notetaker (recording)")
    p.add_argument("--join-at", help="ISO 8601 time for a scheduled bot (default: join now)")
    p.add_argument("--google-login", action="store_true", help="signed-in Google Meet bot")
    p.add_argument("--teams-login", action="store_true", help="signed-in Teams bot")
    p.add_argument("--webhook-url", help="optional bot-level webhook (to verify delivery)")
    p.add_argument("--out", default="poc-recordings", help="directory for the downloaded file")
    p.add_argument("--poll", type=float, default=5.0, help="poll interval in seconds")
    p.add_argument("--timeout", type=float, default=4 * 3600, help="give up after N seconds")
    p.add_argument("--download-base-url", help="rewrite the storage host of the recording URL")
    p.add_argument("--keep", action="store_true", help="do not delete the bot data afterwards")
    args = p.parse_args()
    if not args.api_key:
        p.error("set ATTENDEE_API_KEY or pass --api-key")

    api = Attendee(args.attendee_url, args.api_key)
    t0 = time.monotonic()
    body: dict[str, Any] = {
        "meeting_url": args.meeting_url,
        "bot_name": args.bot_name,
        "recording_settings": {
            "format": "mp3",
            "record_participant_speech_start_stop_events": True,
        },
        "transcription_settings": {"enabled": False},
        "metadata": {"source": "meetmind-poc"},
    }
    if args.join_at:
        body["join_at"] = args.join_at
    if args.google_login:
        body["google_meet_settings"] = {"use_login": True}
    if args.teams_login:
        body["teams_settings"] = {"use_login": True}
    if args.webhook_url:
        body["webhooks"] = [
            {
                "url": args.webhook_url,
                "triggers": [
                    "bot.state_change",
                    "participant_events.join_leave",
                    "participant_events.speech_start_stop",
                ],
            }
        ]
    status, bot = api.call("POST", "/bots", body)
    if status != 201:
        print(f"{stamp(t0)} create failed: HTTP {status} {bot}")
        return 2
    bot_id = bot["id"]
    print(f"{stamp(t0)} created {bot_id} state={bot['state']}")

    state = bot["state"]
    seen_events = 0
    timings: dict[str, float] = {"created": time.monotonic() - t0}
    while state not in TERMINAL:
        if time.monotonic() - t0 > args.timeout:
            print(f"{stamp(t0)} timeout; asking the bot to leave")
            api.call("POST", f"/bots/{bot_id}/leave")
            break
        time.sleep(args.poll)
        status, bot = api.call("GET", f"/bots/{bot_id}")
        if status != 200:
            print(f"{stamp(t0)} poll failed: HTTP {status} {bot}")
            continue
        for event in bot.get("events", [])[seen_events:]:
            sub = f" ({event['sub_type']})" if event.get("sub_type") else ""
            print(f"{stamp(t0)} event {event['type']}{sub}")
        seen_events = len(bot.get("events", []))
        if bot["state"] != state:
            state = bot["state"]
            timings.setdefault(state, time.monotonic() - t0)
            print(f"{stamp(t0)} state -> {state} (recording_state={bot.get('recording_state')})")

    if state != "ended":
        print(f"{stamp(t0)} bot finished in state {state}; no recording")
        return 3

    status, rec = api.call("GET", f"/bots/{bot_id}/recording")
    if status != 200 or not rec or not rec.get("url"):
        print(f"{stamp(t0)} no recording: HTTP {status} {rec}")
        return 4
    url = rec["url"]
    headers: dict[str, str] = {}
    if args.download_base_url:
        original = urllib.parse.urlsplit(url)
        base = urllib.parse.urlsplit(args.download_base_url)
        url = urllib.parse.urlunsplit((base.scheme, base.netloc, original.path, original.query, ""))
        headers["Host"] = original.netloc  # keep the host the URL was signed for
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    ext = os.path.splitext(urllib.parse.urlsplit(rec["url"]).path)[1] or ".mp3"
    target = out_dir / f"{bot_id}{ext}"
    d0 = time.monotonic()
    req = urllib.request.Request(_http_only(url), headers=headers)  # noqa: S310
    with urllib.request.urlopen(req, timeout=300) as res, target.open("wb") as fh:  # noqa: S310
        while chunk := res.read(1 << 20):
            fh.write(chunk)
    size = target.stat().st_size
    start_ms = rec.get("start_timestamp_ms")
    started = datetime.fromtimestamp(start_ms / 1000, tz=UTC).isoformat() if start_ms else "?"
    print(
        f"{stamp(t0)} downloaded {size / 1e6:.2f} MB to {target} in {time.monotonic() - d0:.1f}s "
        f"(recording started {started})"
    )

    participants = api.paginate(f"/bots/{bot_id}/participants")
    events = api.paginate(f"/bots/{bot_id}/participant_events")
    speech = [e for e in events if e.get("event_type") in ("speech_start", "speech_stop")]
    names = ", ".join(p.get("name", "?") for p in participants) or "none"
    print(f"{stamp(t0)} participants: {names}")
    print(f"{stamp(t0)} participant events: {len(events)} ({len(speech)} speech start/stop)")
    rounded = {k: round(v, 1) for k, v in timings.items()}
    print("timings (s since create request): " + json.dumps(rounded))

    if not args.keep:
        status, _ = api.call("POST", f"/bots/{bot_id}/delete_data")
        print(f"{stamp(t0)} delete_data -> HTTP {status}")
    return 0 if size > 0 else 5


if __name__ == "__main__":
    sys.exit(main())
