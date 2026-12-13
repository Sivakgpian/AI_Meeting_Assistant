from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class GlossaryTermCreate(BaseModel):
    term: str = Field(min_length=1, max_length=200)
    aliases: list[str] = Field(default_factory=list, max_length=50)
    case_sensitive: bool = False
    team_id: str | None = None  # None: organisation-wide (org admins only)


class GlossaryTermUpdate(BaseModel):
    term: str | None = Field(default=None, min_length=1, max_length=200)
    aliases: list[str] | None = Field(default=None, max_length=50)
    case_sensitive: bool | None = None


class GlossaryTermOut(BaseModel):
    id: str
    term: str
    aliases: list[str]
    case_sensitive: bool
    team_id: str | None
    team_name: str | None
    created_by_user_id: str | None
    created_at: datetime
    updated_at: datetime
    can_edit: bool


class GlossaryList(BaseModel):
    items: list[GlossaryTermOut]
    can_edit_org: bool  # may add organisation-wide terms
    editable_team_ids: list[str]  # teams where the caller may add terms


class GlossaryImport(BaseModel):
    csv: str = Field(min_length=1, max_length=1_000_000)
    team_id: str | None = None


class GlossaryImportResult(BaseModel):
    created: int
    updated: int
    unchanged: int
    errors: list[str]
