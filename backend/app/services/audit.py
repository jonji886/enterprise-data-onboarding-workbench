from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.masking import is_pii_field, mask_value
from app.models import AuditLog, User


def _mask_detail(detail: dict[str, Any]) -> dict[str, Any]:
    def walk(value: Any, key: str = "") -> Any:
        if isinstance(value, dict):
            return {k: walk(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v, key) for v in value]
        if isinstance(value, str) and key and is_pii_field(key):
            return mask_value(key, value)
        return value

    return walk(detail)


def log(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    action: str,
    entity_type: str,
    entity_id: str | None = None,
    project_id: uuid.UUID | None = None,
    actor: User | None = None,
    detail: dict[str, Any] | None = None,
    ip: str | None = None,
    user_agent: str | None = None,
    request_id: str | None = None,
) -> AuditLog:
    entry = AuditLog(
        tenant_id=tenant_id,
        project_id=project_id,
        actor_id=actor.id if actor else None,
        actor_email=actor.email if actor else "system",
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id)[:80] if entity_id else None,
        detail=_mask_detail(detail or {}),
        ip=ip,
        user_agent=(user_agent or "")[:300] or None,
        request_id=request_id,
    )
    db.add(entry)
    db.flush()
    return entry
