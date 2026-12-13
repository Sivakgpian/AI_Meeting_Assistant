"""The consent text a person accepts before a voice profile is created.

The text is versioned: the exact wording and version are stored on the profile together with
the time of consent. Changing the wording requires a new version string."""

from __future__ import annotations

CONSENT_VERSION = "2026-12-13.v1"

CONSENT_TEXT = (
    "I agree that MeetMind creates a voice profile from me so that it can recognise my voice "
    "in meeting recordings of this organization and label my speech with my name.\n\n"
    "- The profile is a numeric voiceprint (an embedding) derived from a short sample I record "
    "or upload. The sample audio itself is deleted as soon as the voiceprint is computed.\n"
    "- When someone in a meeting I can be identified in confirms that a speaker is me, a "
    "voiceprint of that speaker may be added to my profile to improve recognition.\n"
    "- My voiceprint is used only to label speakers in this organization's meetings. It is not "
    "shared with other organizations or third parties and is not used for any other purpose.\n"
    "- The profile expires automatically after the retention period shown on this page unless I "
    "renew it, and I can delete it at any time, which deletes every stored voiceprint at once.\n"
    "- Administrators can see that I have a profile and can delete it, but they cannot create "
    "one for me."
)


def consent_payload() -> dict[str, str]:
    return {"version": CONSENT_VERSION, "text": CONSENT_TEXT}
