"""Retailer profile, preferences and purchase history (read side)."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.clock import ClockState
from app.core.errors import NotFoundError
from app.db.models import Product, PurchaseEvent, PurchaseHistorySnapshot, Retailer
from app.services.dnc import DncStatus, effective_dnc_map


@dataclass
class RetailerFilters:
    distributor_id: str | None = None
    segment: str | None = None
    city: str | None = None
    state: str | None = None
    language: str | None = None
    dnc: bool | None = None
    q: str | None = None


def list_retailers(session: Session, f: RetailerFilters) -> list[tuple[Retailer, DncStatus]]:
    stmt = select(Retailer).options(selectinload(Retailer.preferences)).order_by(Retailer.retailer_id)
    if f.distributor_id:
        stmt = stmt.where(Retailer.distributor_id == f.distributor_id)
    if f.segment:
        stmt = stmt.where(Retailer.segment == f.segment)
    if f.city:
        stmt = stmt.where(Retailer.city == f.city)
    if f.state:
        stmt = stmt.where(Retailer.state == f.state)
    if f.language:
        stmt = stmt.where(Retailer.preferred_language == f.language)
    if f.q:
        like = f"%{f.q.strip()}%"
        stmt = stmt.where(Retailer.name.ilike(like) | Retailer.retailer_id.ilike(like))
    retailers = list(session.scalars(stmt))
    dnc = effective_dnc_map(session, [r.retailer_id for r in retailers])
    rows = [(r, dnc.get(r.retailer_id) or DncStatus(r.retailer_id, False, None, None, None)) for r in retailers]
    if f.dnc is not None:
        rows = [row for row in rows if row[1].is_dnc == f.dnc]
    return rows


def get_retailer(session: Session, retailer_id: str) -> Retailer:
    retailer = session.scalars(
        select(Retailer).where(Retailer.retailer_id == retailer_id)
        .options(selectinload(Retailer.preferences), selectinload(Retailer.preferred_brands),
                 selectinload(Retailer.distributor))
    ).first()
    if retailer is None:
        raise NotFoundError(f"Retailer {retailer_id} not found")
    return retailer


@dataclass
class HistoryRow:
    snapshot: PurchaseHistorySnapshot
    product: Product
    days_since_last_order: int


def get_history(session: Session, clock: ClockState, retailer_id: str
                ) -> tuple[list[HistoryRow], list[PurchaseEvent]]:
    get_retailer(session, retailer_id)
    snaps = session.scalars(
        select(PurchaseHistorySnapshot).where(PurchaseHistorySnapshot.retailer_id == retailer_id)
        .options(selectinload(PurchaseHistorySnapshot.product))
        .order_by(PurchaseHistorySnapshot.order_date.desc(), PurchaseHistorySnapshot.sku_id)
    ).all()
    events = session.scalars(
        select(PurchaseEvent).where(PurchaseEvent.retailer_id == retailer_id)
        .order_by(PurchaseEvent.event_date.desc(), PurchaseEvent.id.desc())
    ).all()
    latest_event: dict[str, PurchaseEvent] = {}
    for e in events:  # newest first: keep the most recent dated purchase per SKU
        latest_event.setdefault(e.sku_id, e)
    rows = []
    for s in snaps:
        last_date = max(s.order_date, latest_event[s.sku_id].event_date) if s.sku_id in latest_event else s.order_date
        rows.append(HistoryRow(s, s.product, (clock.business_date - last_date).days))
    return rows, list(events)
