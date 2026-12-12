from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from meetmind.api.schemas.common import ORMModel
from meetmind.db.models import TeamRole


class TeamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)


class TeamUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)


class TeamOut(ORMModel):
    id: str
    name: str
    slug: str
    description: str | None
    created_at: datetime
    member_count: int = 0
    my_role: TeamRole | None = None


class MemberAdd(BaseModel):
    user_id: str
    role: TeamRole = TeamRole.member


class MemberUpdate(BaseModel):
    role: TeamRole


class MemberOut(BaseModel):
    user_id: str
    email: str
    name: str
    role: TeamRole
    joined_at: datetime
