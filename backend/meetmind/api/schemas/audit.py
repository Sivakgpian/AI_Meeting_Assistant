from __future__ import annotations

from datetime import datetime

from meetmind.api.schemas.common import ORMModel


class AuditOut(ORMModel):
    id: str
    action: str
    actor_user_id: str | None
    target_type: str | None
    target_id: str | None
    ip: str | None
    meta: dict
    created_at: datetime
