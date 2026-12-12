"""Domain errors mapped to HTTP responses by the API layer."""

from __future__ import annotations


class MeetMindError(Exception):
    status_code = 500
    code = "internal_error"

    def __init__(self, message: str | None = None, *, details: dict | None = None) -> None:
        super().__init__(message or self.code)
        self.message = message or self.code
        self.details = details or {}


class NotFoundError(MeetMindError):
    status_code = 404
    code = "not_found"


class ConflictError(MeetMindError):
    status_code = 409
    code = "conflict"


class ValidationError(MeetMindError):
    status_code = 422
    code = "validation_error"


class AuthenticationError(MeetMindError):
    status_code = 401
    code = "authentication_required"


class PermissionDeniedError(MeetMindError):
    status_code = 403
    code = "permission_denied"


class RateLimitedError(MeetMindError):
    status_code = 429
    code = "rate_limited"


class SetupRequiredError(MeetMindError):
    status_code = 409
    code = "setup_required"
