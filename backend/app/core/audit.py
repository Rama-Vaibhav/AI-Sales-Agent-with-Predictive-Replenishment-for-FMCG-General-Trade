"""Audit logging + request correlation IDs."""
from __future__ import annotations

import contextvars
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import AuditLog
from app.domain.enums import Actor

correlation_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "correlation_id", default=None
)


def audit(
    session: Session,
    *,
    actor: Actor,
    action: str,
    entity_type: str | None = None,
    entity_id: str | None = None,
    payload: dict[str, Any] | None = None,
    call_id: str | None = None,
) -> AuditLog:
    """Add an audit row to the caller's transaction (committed with the business change)."""
    row = AuditLog(
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        payload=payload or {},
        call_id=call_id,
        correlation_id=correlation_id_var.get(),
    )
    session.add(row)
    return row
