from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from meetmind.api.schemas.common import ORMModel
from meetmind.db.models import TeamRole


class TeamMembershipOut(BaseModel):
    team_id: str
    team_name: str
    role: TeamRole


class UserOut(ORMModel):
    id: str
    email: EmailStr
    name: str
    is_org_admin: bool
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None = None
    teams: list[TeamMembershipOut] = []


class OrgOut(ORMModel):
    id: str
    name: str
    slug: str
    settings: dict


class SetupStatus(BaseModel):
    needs_setup: bool
    allow_registration: bool
    version: str


class SetupRequest(BaseModel):
    org_name: str = Field(min_length=2, max_length=200)
    email: EmailStr
    name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=10, max_length=256)


class RegisterRequest(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=10, max_length=256)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 (not a secret)
    expires_in: int
    user: UserOut


class MeResponse(BaseModel):
    user: UserOut
    organization: OrgOut


class InviteCreate(BaseModel):
    email: EmailStr
    is_org_admin: bool = False
    team_id: str | None = None
    team_role: TeamRole | None = None


class InviteOut(ORMModel):
    id: str
    email: EmailStr
    is_org_admin: bool
    team_id: str | None
    team_role: str | None
    expires_at: datetime
    accepted_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime
    link: str | None = None  # only returned once, at creation


class InvitePreview(BaseModel):
    email: EmailStr
    org_name: str
    team_name: str | None = None
    expires_at: datetime


class AcceptInviteRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=10, max_length=256)


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=10, max_length=256)


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    is_org_admin: bool | None = None
    is_active: bool | None = None
