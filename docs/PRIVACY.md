# Privacy and consent

## Principles

1. Audio, transcripts, and summaries never leave the organization's infrastructure unless an admin
   explicitly configures a cloud LLM provider.
2. Recording is announced: the bot joins under a name that says it is recording, and the browser
   recorder shows a consent notice before capture starts. The notice text is configurable per
   organization (`organizations.settings.consent_text`).
3. Voiceprints are biometric data. Enrollment (Phase 6) requires the person's own explicit consent,
   recorded with timestamp and consent-text version; profiles can be deleted by the person at any
   time and expire under the organization's retention setting.
4. Access follows team membership and per-meeting visibility; org admins can read everything and
   every read of audio or export is audited.
5. Deleting a meeting removes the recording objects, derived audio, transcript versions,
   intelligence output, search index entries, and any embeddings, and writes an audit entry.

## Data inventory (grows with each phase)

| Data | Where | Retention |
|---|---|---|
| Accounts, teams, roles | Postgres | until deleted by an admin |
| Refresh tokens | Postgres (hashed) | 30 days or until revoked |
| Audit log | Postgres | organization policy (Phase 7) |
| Recordings and derived audio | S3 bucket (private) | organization retention policy (Phase 7) |
| Transcripts, summaries | Postgres | with the meeting |
| Voiceprints | Postgres (pgvector) | per-profile `retention_until`; deletable by the person |
| Platform credentials (bot, calendar) | Postgres, Fernet-encrypted | until the connection is removed |

## Jurisdiction notes

Two-party consent regions require every participant's consent to record. Illinois BIPA and GDPR
Article 9 treat voiceprints as biometric data: written consent and a retention schedule are
required before Phase 6 is enabled for a team.
