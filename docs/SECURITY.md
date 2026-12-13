# Security notes

## Threat model (summary)

MeetMind runs on-premises for one organization. Protected assets: meeting audio, transcripts,
summaries, voiceprints (Phase 6), platform credentials (Phase 5/7). Adversaries considered:
an unauthenticated network client, a malicious or careless member, a compromised browser session,
and prompt injection through meeting content.

## Controls in place (Phase 0)

| Area | Control |
|---|---|
| Authentication | Argon2id passwords; 15-min JWT access tokens; rotating refresh cookie (`httpOnly`, `SameSite=Strict`, `Secure` in production) with reuse detection |
| CSRF | Cookie-authenticated endpoints require `X-Requested-With: MeetMind` |
| Registration | Closed by default after setup; invite links expire in 7 days and are single-use |
| Authorization | Org admin / team admin / member roles enforced in FastAPI dependencies |
| Brute force | Per-IP rate limits on setup, login, register, invite accept (Redis) |
| Audit | Append-only `audit_log`; admin-only read API and UI |
| Secrets | `MM_SECRET_KEY` signs tokens and derives the Fernet key for stored credentials; never log it |
| Transport | Terminate TLS at Caddy (Phase 7); set `MM_TRUST_PROXY=true` only behind the proxy |
| Error handling | Domain errors return `{error: {code, message}}`; stack traces never reach clients |

## Planned controls

- Presigned, short-lived audio URLs and a private bucket (Phase 1).
- Recording consent notice on bot join and in the browser recorder; stored per meeting (Phase 1/5).
- Prompt-injection guard (implemented in Phase 3, `intelligence/prompts.py` and `transcript.py`): transcript lines are passed inside a `<transcript>` block as data, any `<transcript>`-like tag spoken in the meeting is neutralised, control characters are stripped, the system prompt tells the model to ignore instructions inside the block, the model has no tools, outputs must match a JSON schema, and every evidence quote is verified against the spoken text (unverified quotes are flagged in the UI). Ask follows the same rules and its citations are validated against the meeting duration.
- Retention policies and secure deletion, OIDC single sign-on, API keys, security headers at the proxy: implemented in Phase 7 (see below).
- Content Security Policy (not yet; see known gaps).

## Phase 7 controls

| Area | Control |
|---|---|
| API keys | `mm_<prefix>_<secret>`, shown once; stored as HMAC-SHA256 keyed from `MM_SECRET_KEY` (a DB dump alone cannot verify or forge keys). Accepted only in the `Authorization` header (never in URLs). `read` keys are limited to GET/HEAD/OPTIONS. Keys cannot list/create/revoke keys (signed-in session required). Failed attempts are limited to 10/min per IP and audited (`auth.api_key_failed`); use is audited at most hourly per key (`auth.api_key_used`); creation and revocation are audited. Owner or org admin can revoke. Revoked/expired keys are purged 90 days later. |
| Share links | 32-byte random token, stored as SHA-256; expiry mandatory, at most 30 days; revocable; exposes only what was chosen (notes / transcript / audio). Creating requires edit rights on the meeting. Public view is rate-limited (60/min per IP), returns one generic 404 for unknown/expired/revoked tokens, is sent with `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, `X-Robots-Tag: noindex`, and every view is audited with IP and user agent. Audio uses the existing HMAC-signed streaming link, capped at 4 h and at the link's expiry. |
| OIDC | Authorization code flow with PKCE (S256), `state` and `nonce` in a 10-minute HS256-signed cookie (`SameSite=Lax`, `httpOnly`, path-scoped). ID tokens are verified against the provider's JWKS (RS256), issuer (Microsoft tenant template resolved from `tid`), audience, `azp` for multi-audience tokens, expiry and nonce. Email must be verified: Google `email_verified`; Microsoft only with `email_verified`/`xms_edov` or when sign-in is restricted to one configured tenant (mitigates the "nOAuth" email-claim spoofing); personal Microsoft accounts are refused. Optional domain allow-list. Unknown users are refused unless auto-provisioning is on (then they are created as non-admin members). The SPA receives a one-time code (60 s, single use, bound to the browser by a cookie), never a token in a URL. Sign-in in a browser revokes that browser's previous session. |
| Calendar | ICS URLs are encrypted at rest (Fernet) and never returned by the API (only the host). Fetching is SSRF-guarded: http(s) only, no embedded credentials, every host and redirect hop must resolve to public addresses (loopback, RFC 1918, link-local incl. cloud metadata, multicast, reserved are refused), at most 3 redirects, 20 s timeout, 5 MB cap. Users only see and manage their own calendars. |
| Retention | Per-org `retention_days`, changed by org admins only (audited with before/after). Deletion removes every storage object under the meeting prefix first, then the meeting row; transcripts, words, speakers, intelligence, action items, jobs and share links cascade. One audit entry per deleted meeting. Expired voice profiles are purged through the Phase 6 contract. The admin "Run now" button acts only on the admin's own organization (meetings, share links, API keys); the daily worker run and `meetmind retention run` cover every organization and also expire voice profiles. |
| Metrics | `/metrics` requires `Authorization: Bearer $MM_METRICS_TOKEN` when set; Caddy returns 404 for `/metrics` from outside in any case. Metrics carry counts only, no titles or user data. |
| Proxy | Caddy terminates TLS (automatic Let's Encrypt), sends HSTS, `nosniff`, `X-Frame-Options: DENY`, a strict referrer policy and a permissions policy; only ports 80/443 are published. |

## Security review, Phases 0-7 (2026-12-13)

Reviewed: every router under `backend/meetmind/api/routers`, the auth dependencies, and the Phase 7 modules.

What is enforced:

- **Org scoping.** Every authenticated endpoint resolves the user from the token and checks `org_id` (meetings through `meetings/access.py`: org admins see all, others their own and team-visible meetings; edits need owner, team admin or org admin). Search uses the same visibility query. Admin endpoints (`/admin/*`, `/audit`, `/jobs`, `/jobs/system`) require org admin.
- **Unauthenticated surfaces** are deliberately few: health, setup status / first-run setup, login, refresh/logout (CSRF header), invite preview/accept, `/auth/providers`, the OIDC start/callback/exchange endpoints, `GET /share/{token}`, the signed audio stream, the Attendee webhook (HMAC-SHA256 signature checked in constant time, `capture/signatures.py`) and `/metrics` (token).
- **Secrets at rest**: passwords Argon2id; refresh tokens, invites and share tokens SHA-256; API keys HMAC; calendar URLs Fernet. Nothing secret is logged (OIDC and calendar errors log only codes and hosts).
- **Audit** covers sign-ins (password and OIDC, success and failure), password changes, user/team/invite changes, meeting edits, deletions and audio access, exports, share link creation/revocation/views, API key lifecycle and use, retention policy changes and deletions, calendar connections and bots scheduled from calendars.

Known gaps (accepted for now, revisit before exposing to untrusted networks):

- No Content-Security-Policy header yet (the SPA would need a nonce-free policy review first); the other headers are set by Caddy.
- The calendar SSRF check resolves the host before connecting; DNS rebinding between the check and the connection is not prevented. Run the server with egress filtering if this matters.
- Rate limits fail open when Redis is down (deliberate, to avoid lock-outs); brute-force protection depends on Redis being healthy.
- Share-link audio uses a bearer-style signed URL; anyone who obtains the URL can stream the file until it expires (max 4 h).
- API keys inherit the owner's full permissions (no per-endpoint scopes beyond read/write); an org admin's write key is an admin credential.
- OIDC sign-in with Google and Microsoft is implemented and tested against a locally signed provider, but has not been exercised against the real providers (needs OAuth client IDs).
- The access token lives in browser memory and the WebSocket passes it as a query parameter (`?token=`); it is short-lived (15 min), but Caddy's JSON access log records request URIs including query strings, so treat container logs as sensitive (or drop the `log` block from the Caddyfile).

## Operational guidance

- Generate `MM_SECRET_KEY` with `openssl rand -hex 32` and rotate it only with a planned re-login of all users. Rotating it also invalidates every API key and makes stored calendar URLs unreadable (users must reconnect calendars).
- Keep Postgres, Redis, and storage on the internal Docker network; expose only the proxy (`compose.prod.yml` does this).
- Back up Postgres and the storage bucket together (`infra/scripts/backup.sh`) and keep a copy of `.env` (or at least `MM_SECRET_KEY`) in a separate secret store.
- Set `MM_METRICS_TOKEN` and `GRAFANA_ADMIN_PASSWORD`; reach Grafana only through an SSH tunnel.
