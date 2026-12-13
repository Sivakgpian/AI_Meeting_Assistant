# Meeting capture (Phase 5)

MeetMind gets recordings three ways:

| Way | Needs | Where |
|---|---|---|
| Upload a file | nothing | `/upload` |
| Browser recorder (in-person meetings, or a call in another tab) | a current Chrome/Edge/Firefox on `https://` or `localhost` | `/record` |
| Notetaker bot joins Google Meet / Teams / Zoom | a running Attendee server and platform accounts (below) | `/capture` |

All three end the same way: the original file is stored untouched as the meeting's `original`
recording and the processing pipeline runs (preprocess, VAD, ASR, diarization, ...).

## Status: verified / unverified

Everything that needs the company's meeting accounts is **unverified** until the PoC below has
been run against a real meeting. Nothing in this table is claimed beyond what was exercised.

| Item | Status | How it was checked |
|---|---|---|
| Meeting-link detection and normalisation (Meet, Teams `meetup-join` / `meet` / `teams.live.com`, Zoom incl. vanity subdomains, `zoomgov.com`, Outlook Safe Links, Google redirects) | verified | unit tests `tests/unit/test_capture_urls.py` |
| Webhook signature check (HMAC-SHA256 over canonical JSON, base64, `X-Webhook-Signature`) | verified against Attendee's published algorithm | unit tests reproduce Attendee's `sign_payload` verbatim, including the `requests(json=...)` body formatting |
| Bot API flow: create bot (MP3, transcription off, speech events on), duplicate-link guard, webhooks (valid / invalid / missing / replayed), participant and speech events, recording download into storage, processing job queued, Attendee copy deleted, polling fallback, leave, scheduled bots, "ended without recording" | verified against a stand-in Attendee (httpx `MockTransport`) | `tests/integration/test_phase5_capture.py` (real Postgres/Redis via testcontainers; product code is the real HTTP client) |
| Browser recorder output accepted by the upload endpoint and by ffmpeg (WebM/Opus without a duration header, as MediaRecorder writes it) | verified | integration test `test_browser_recorder_upload_path` (file produced by ffmpeg writing WebM to a pipe) |
| `/record` page in a real browser (microphone permission, tab-audio mixing, level meter, pause/resume, upload) | **unverified** | builds and lints; needs a manual run in Chrome/Edge |
| Attendee sidecar compose (`infra/attendee`) | **unverified** | `docker compose config` passes; the image was not built and the stack was not started (build takes ~10 min and the dev PC has ~5 GB RAM for WSL) |
| Real Attendee server: bot joins a Google Meet as a guest | **unverified** (needs a Meet test meeting and someone to admit the bot) | run the PoC |
| Signed-in Google Meet bot | **unverified** (needs a Google Workspace notetaker account + SAML setup in Attendee) | |
| Microsoft Teams bot | **unverified** (needs an M365 bot account) | |
| Zoom bot | **unverified, pending** (needs a Zoom Meeting SDK app: client id/secret in Attendee, and a signed-in bot user with ZAK tokens for meetings that disallow anonymous joins) | |
| Attendee writing recordings into MeetMind's SeaweedFS (`AWS_ENDPOINT_URL`) and MeetMind downloading through the signed URL with `MM_ATTENDEE_DOWNLOAD_BASE_URL` | **unverified** | needs the running sidecar |
| Webhook delivery from the Attendee container to the API (`host.docker.internal`) | **unverified** | needs the running sidecar; polling covers it if it does not work |

## How it works

```
/capture  --POST /api/v1/capture/bots-->  MeetMind API --POST /api/v1/bots--> Attendee
                                              ^                                  |
          signed webhooks (bot.state_change,  |  <-------------------------------+
          participant_events.*)  or polling   |    bot joins the call as
          every 60 s by the worker            |    "MeetMind Notetaker (recording)"
                                              |
   state "ended" -> GET /bots/{id}/recording -> presigned URL -> stream into MeetMind storage
                 -> Recording(kind=original) + consent notice -> processing job queued
                 -> POST /bots/{id}/delete_data (Attendee's copy removed after our commit)
```

- One active bot per meeting link per organisation (`bot_sessions` partial unique index on the
  normalised URL). The same meeting copied from Outlook, Google Calendar or a chat message
  normalises to the same URL.
- Bots joining more than 15 minutes in the future are only recorded; the worker creates them
  at Attendee shortly before the join time (Attendee launches scheduled bots ~5 min early).
- Webhooks are authenticated only by the HMAC signature (no user session). Replays are ignored
  by Attendee's `idempotency_key`. Every delivery is stored in `capture_events`. If the create
  response was lost (timeout) although Attendee created the bot, the first signed webhook
  carrying MeetMind's `bot_metadata.meetmind_bot_session_id` attaches the Attendee bot id to that
  still-unlinked, active bot session.
- When Attendee cannot reach the API (typical in development), the worker polls active bots
  every `MM_CAPTURE_SYNC_INTERVAL_S` seconds; operators can run the same once with
  `meetmind capture sync`. `meetmind capture status` prints the configuration state.
- Participants (`meeting_participants`) and platform speech start/stop events
  (`capture_speech_events`, converted to recording offsets once the recording start time is
  known) are kept as speaker-naming hints for later stages (`meetmind.capture.hints`).
- Failures (bot refused, never admitted, no recording, download errors after 5 attempts) are
  written to the bot session and to the meeting's `error`, with Attendee's reason translated
  (for example "Nobody admitted the bot from the waiting room").

## Running Attendee (sidecar)

Attendee: <https://github.com/attendee-labs/attendee> (Elastic License 2.0; free for internal
use). Pinned release: **v1.113.0** (2026-12-11). Releases are pushed to GHCR but the image is not
publicly pullable (checked 2026-12-13), so `infra/attendee/docker-compose.yml` builds that tag from
Git. The image is **x86-only** (`--platform=linux/amd64`, amd64 Chrome; ARM64 is an open upstream
roadmap item), so it cannot run on ARM hosts such as Oracle's free A1 VMs.

1. Start MeetMind's core stack first (`make up`): Attendee joins the `meetmind_default` network
   to store recordings in the SeaweedFS bucket.
2. `cd infra/attendee && cp .env.example .env`, then generate the two keys:
   `docker compose run --rm attendee-app python init_env.py` and copy
   `CREDENTIALS_ENCRYPTION_KEY` and `DJANGO_SECRET_KEY` into `.env`.
3. `docker compose build` (5-10 min), `docker compose up -d`,
   `docker compose exec attendee-app python manage.py migrate`.
4. Open <http://localhost:8001>, sign up, confirm with the link printed in
   `docker compose logs attendee-app`, then set `DISABLE_SIGNUP=true` in `.env`.
5. In the dashboard: create an **API key**; under **Settings -> Webhooks** copy the **webhook
   secret** (base64). Add platform credentials (Zoom app, bot logins) as needed.
6. MeetMind `.env`:

   ```
   MM_ATTENDEE_URL=http://localhost:8001
   MM_ATTENDEE_API_KEY=<api key>
   MM_ATTENDEE_WEBHOOK_SECRET=<webhook secret>
   MM_ATTENDEE_WEBHOOK_URL=http://host.docker.internal:8000/api/v1/capture/attendee/webhook
   MM_ATTENDEE_DOWNLOAD_BASE_URL=http://localhost:8333
   ```

   Restart the API and the worker. `/capture` shows the configuration reason until this is done.

Resources: each bot runs one Chrome inside `attendee-worker`. Upstream's Kubernetes launcher
reserves 4 vCPU, 4 GiB RAM and 10 GiB disk per bot pod (`bots/bot_pod_creator`); real usage for an
audio-only bot is not measured. `--concurrency 2` in our compose allows two bots at once. On the
dev PC (5 GB for WSL) run one bot at a time and stop Attendee when it is not needed
(`docker compose stop`). Production: follow upstream's Kubernetes launcher
(`LAUNCH_BOT_METHOD=kubernetes`) with `attendee.settings.production`, HTTPS webhooks
(`REQUIRE_HTTPS_WEBHOOKS=true`) and SMTP for the dashboard.

### Webhook setup

MeetMind sends a bot-level webhook with every bot it creates when `MM_ATTENDEE_WEBHOOK_URL` is
set (triggers `bot.state_change`, `participant_events.join_leave`,
`participant_events.speech_start_stop`). Alternatively configure a project-level webhook in the
Attendee dashboard with the same URL and triggers. Attendee signs both with the project's
webhook secret. Requests without a valid `X-Webhook-Signature` get 401; with no secret
configured the endpoint answers 503 and MeetMind relies on polling.

## Platform account requirements

From Attendee's guides (<https://docs.attendee.dev/guides/signedinbots>, README):

| Platform | Guest join | What the company must provide |
|---|---|---|
| Google Meet | works when the host admits the bot (or the meeting allows it); blocked for Workspace meetings restricted to the organisation | For signed-in bots: a Google Workspace domain with a dedicated, non-admin **notetaker account**, SAML SSO with Attendee as identity provider (certificate + key uploaded under Settings -> Bot Logins), request flag `google_meet_settings.use_login`. Google limits concurrent meetings per account. |
| Microsoft Teams | anonymous join needs a tenant that allows anonymous users and someone to admit the bot. Since mid-2026 Teams also **detects external bots by default** (MC1251206): detected bots wait in the lobby even when bypass is allowed, unregistered ones are listed as "Suspected threats", and `ExternalBotAccessMode BlockDetectedBots` (MC1459141) stops them entirely. For meetings in our own tenant the admin sets `Set-CsTeamsMeetingPolicy -ExternalBotAccessMode AllowAllBots` on the policy of MeetMind users (spelling differs between Microsoft pages; check with `Get-CsTeamsMeetingPolicy`). Attendee v1.113.0 hides non-signed-in Teams bots from this detection; do not rely on that, it evades a Microsoft security control and can break at any time | For signed-in bots: an **M365 bot account** (dedicated tenant recommended, no MFA), added under Settings -> Bot Logins (Teams), flag `teams_settings.use_login`. A bot account from another tenant joins as "External" and is still subject to bot detection. Signed-in bots do not work for Teams personal (`teams.live.com`) meetings (upstream issue #1118). |
| Zoom | **pending**: needs a Zoom Marketplace "General App" with the Meeting SDK enabled (client id/secret under Attendee project credentials); an unpublished app only joins its owner's meetings | For meetings that forbid anonymous joins: a **signed-in bot user** and a ZAK token service (`callback_settings.zoom_tokens_url`; ZAK tokens live 5 minutes). Not wired into MeetMind yet. |

MeetMind does not send the signed-in flags yet; they become per-organisation settings once an
account exists to test them. The PoC script accepts `--google-login` / `--teams-login` to try
them directly. MeetMind also does not send `automatic_leave_settings` yet, so Attendee's defaults
apply: leave after 15 minutes in the lobby, after 60 s as the only participant, and after 10 minutes
of silence once the bot has been in for 20 minutes (a quiet meeting can lose its bot).

For Teams-only organisations a route without any bot exists: Microsoft Graph serves Teams' own
cloud recordings (`OnlineMeetingRecording.Read.All` plus an application access policy, change
notifications on `getAllRecordings`; Teams APIs are unmetered since 2025-08-25). Not built; see
docs/MVP_DEPLOYMENT.md section 4.

## Proof of concept procedure

`infra/attendee/poc/poc_bot.py` is standalone (stdlib only, no MeetMind imports):

```bash
export ATTENDEE_API_KEY=...
python infra/attendee/poc/poc_bot.py --meeting-url "https://meet.google.com/abc-defg-hij" \
    --download-base-url http://localhost:8333
```

It creates a bot exactly like MeetMind does, prints every state change with timings, downloads
the recording into `poc-recordings/`, lists participants and speech events, and deletes the
bot's data (`--keep` to skip). Procedure per platform:

1. Start a test meeting with a second person (or a second device) talking for 2-3 minutes.
2. Run the PoC; admit the bot from the waiting room/lobby when it knocks.
3. End the meeting (or remove the bot). Expect `post_processing -> ended` within ~1 minute.
4. Check the MP3 plays, the participant list is right and speech events exist.
5. Record the result (platform, guest or signed-in, join time, end-to-recording time) in the
   status table above. Only then switch the platform to "verified".

After the PoC passes, the same meeting through `/capture` should end with a meeting in
"processing" and later a transcript.

## Browser recorder

`/record` uses `MediaRecorder` (`audio/webm;codecs=opus`, falling back to Ogg/Opus or MP4 when
the browser lacks WebM). A consent checkbox ("Everyone in this meeting knows it is being
recorded") must be ticked before recording starts; the confirmation, the user's name and the
time are stored as the meeting's consent notice (`source=browser`, upload field
`consent_notice`, required for browser uploads). Optional tab/system audio comes from
`getDisplayMedia` and is mixed with the microphone through the Web Audio API. Chunks are
collected every second; the file is uploaded through the normal upload endpoint with progress.
MediaRecorder files have no duration in their header; `meetmind.audio.ffmpeg.probe` measures
it by decoding when ffprobe reports none.

## API

| Method | Path | Auth | Notes |
|---|---|---|---|
| GET | `/api/v1/capture/status` | user | `configured`, `reason`, webhook state, bot name |
| POST | `/api/v1/capture/bots` | user | `{meeting_url, title?, team_id?, visibility?, join_at?}`; 422 not configured / not a meeting link, 409 bot already active for the link; audited |
| GET | `/api/v1/capture/bots?active=` | user | bots of meetings the user can see |
| GET | `/api/v1/capture/bots/{id}` | user | includes participants |
| POST | `/api/v1/capture/bots/{id}/leave` | meeting editor | leave, or cancel before joining; audited |
| POST | `/api/v1/capture/attendee/webhook` | HMAC signature | Attendee events |

## Sources

- API reference: <https://docs.attendee.dev/api-reference> and the OpenAPI file
  <https://github.com/attendee-labs/attendee/blob/v1.113.0/docs/openapi.yml>
- Webhooks (payload, triggers, signature, retries): <https://docs.attendee.dev/guides/webhooks>
- Participant events: <https://docs.attendee.dev/guides/participantevents>
- Signed-in bots: <https://docs.attendee.dev/guides/signedinbots>
- Bot states and recording: <https://docs.attendee.dev/guides/basics>
- Source used to confirm details the docs leave out (v1.113.0): `bots/serializers.py`
  (recording settings `format: mp3`, `record_participant_speech_start_stop_events`,
  `transcription_settings.enabled`, Participant/ParticipantEvent/Recording serializers),
  `bots/webhook_utils.py` (signature), `bots/tasks/deliver_webhook_task.py` (header, body),
  `bots/models.py` (states, event sub types), `attendee/settings/base.py` (environment),
  `dev.docker-compose.yaml` (services).
