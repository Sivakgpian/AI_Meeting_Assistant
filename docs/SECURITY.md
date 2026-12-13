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
- Retention policies and secure deletion of storage objects, rows, search index, and embeddings (Phase 7).
- OIDC single sign-on (Phase 7); API keys with scopes (Phase 7).
- Content Security Policy and security headers at the proxy (Phase 7).

## Operational guidance

- Generate `MM_SECRET_KEY` with `openssl rand -hex 32` and rotate it only with a planned re-login of all users.
- Keep Postgres, Redis, and storage on the internal Docker network; expose only the proxy.
- Back up Postgres and the storage bucket together (Phase 7 script).
