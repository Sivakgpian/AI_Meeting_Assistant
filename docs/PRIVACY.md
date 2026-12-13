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
| Voiceprints (`speaker_embeddings`) | Postgres (pgvector) | per-profile `retention_until` (default 365 days from the person's last consent/enrollment); deleted with the profile, on request, by an admin, or when the meeting a confirmed sample came from is deleted |
| Consent records (`speaker_profiles`: time, text, version) | Postgres | with the profile; the audit log keeps consent/enrollment/deletion events |
| Meeting cluster centroids (`meeting_speaker_embeddings`) | Postgres (pgvector) | only computed when the org has consented profiles; deleted with the meeting; unmatched ones purged after 90 days (`MM_SPEAKER_CENTROID_RETENTION_DAYS`) |
| Enrollment audio | API temp directory only | deleted as soon as the voiceprint is computed (never stored) |
| Platform credentials (bot, calendar) | Postgres, Fernet-encrypted | until the connection is removed |

## Voice profiles and speaker identification (Phase 6, biometric data)

Why this section is strict: the project plan's research lists a 2026 biometric-privacy lawsuit
against Fireflies.ai over voice data among the top complaints about that product. Voiceprints are
biometric identifiers under Illinois BIPA, Texas CUBI, Washington's biometric law and GDPR
Article 9, so MeetMind treats them as the most sensitive data it holds and makes the safe path the
only path.

1. **Explicit, personal opt-in.** A voice profile exists only after the person ticks a consent box
   on their own Settings page and submits `POST /speaker-profiles/me/consent` with the version of
   the text they saw. The exact consent text, its version and the time are stored on the profile
   and the event is audited (`speaker_profile.consent_given`). If the wording changes (new
   `CONSENT_VERSION`), existing profiles stop being used until the person accepts again.
2. **Nobody can enroll someone else.** Every profile write acts on the authenticated user only
   (`/speaker-profiles/me/...`); there is no endpoint that takes a target user. Org admins can list
   profiles (without vectors) and delete them, never create or add to one.
3. **Purpose limitation.** Voiceprints are used for one thing: labelling speakers in this
   organization's meetings. They are never returned by any API (admin listing included), never
   exported, never compared across organizations, and never sent to an LLM or third party.
4. **No raw audio kept.** The enrollment sample (10-120 s) is written to a temporary directory,
   decoded, embedded in a short-lived child process and deleted in a `finally` block whatever the
   outcome. Only the 256-number embedding is stored.
5. **Data minimisation in meetings.** Cluster centroids of a meeting are computed only when the
   organization has at least one consented profile (otherwise the stage is skipped and nothing is
   computed). They are not linked to anyone unless they match a consented profile or a user
   confirms who the speaker is, are deleted with the meeting, and unmatched ones are purged after
   90 days.
6. **Learning only from confirmations, bounded and reversible.** When a user assigns a meeting
   speaker to a person with a profile, that centroid may be added as a "confirmed" sample (at most
   20; consent text tells the person this happens; `MM_SPEAKER_LEARN_FROM_CONFIRMATIONS=false`
   turns it off). Learning only adds to a voiceprint the person started with their own recording
   (an assignment never creates one) and only under their current, unexpired consent. A voice
   clearly unlike the profile (cosine below `MM_SPEAKER_LEARN_MIN_SCORE`, default 0.35, above
   every different-speaker score of the calibration run) is never learned; unassigning removes
   the sample; rejecting a voiceprint match blocks that pair for good. Each learned sample is
   audited.
7. **Retention.** Profiles expire `MM_SPEAKER_PROFILE_RETENTION_DAYS` (default 365) after the
   person's last consent or enrollment; `purge_expired` (daily retention job, or
   `meetmind speakers purge`) deletes the profile and every embedding and audits it
   (`speaker_profile.deleted`, reason `retention_expired`). Confirmed samples do not extend
   retention; only the person's own action does.
8. **Deletion on request and on revocation.** "Delete my voice profile" (and the admin delete)
   removes the profile and all its embeddings immediately in one transaction and audits the count.
   Speakers already named in past meetings keep their names (a name is not biometric data);
   reprocessing a meeting no longer matches them.
9. **Wrong names are worse than no names.** Matching needs a cosine similarity of at least
   `MM_SPEAKER_MATCH_THRESHOLD` and a lead of `MM_SPEAKER_MATCH_MARGIN` over the next candidate;
   ambiguous speakers stay anonymous. A user's rename or assignment is never overridden.

## Jurisdiction notes

Two-party consent regions require every participant's consent to record. Illinois BIPA and GDPR
Article 9 treat voiceprints as biometric data: written consent and a retention schedule are
required before Phase 6 is enabled for a team.
