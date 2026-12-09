"""Do-Not-Call: effective status = the most recent registry entry (append-only)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import DncRegistry


@dataclass(frozen=True)
class DncStatus:
    retailer_id: str
    is_dnc: bool
    source: str | None
    since: datetime | None
    reason: str | None


def effective_dnc_map(session: Session, retailer_ids: list[str] | None = None) -> dict[str, DncStatus]:
    stmt = select(DncRegistry).order_by(DncRegistry.created_at, DncRegistry.id)
    if retailer_ids is not None:
        stmt = stmt.where(DncRegistry.retailer_id.in_(retailer_ids))
    latest: dict[str, DncRegistry] = {}
    for row in session.scalars(stmt):
        latest[row.retailer_id] = row
    return {rid: DncStatus(rid, row.is_dnc, row.source.value, row.created_at, row.reason)
            for rid, row in latest.items()}


def effective_dnc(session: Session, retailer_id: str) -> DncStatus:
    status = effective_dnc_map(session, [retailer_id]).get(retailer_id)
    return status or DncStatus(retailer_id, False, None, None, None)


def dnc_history(session: Session, retailer_id: str) -> list[DncRegistry]:
    return list(session.scalars(select(DncRegistry).where(DncRegistry.retailer_id == retailer_id)
                                .order_by(DncRegistry.created_at, DncRegistry.id)))
