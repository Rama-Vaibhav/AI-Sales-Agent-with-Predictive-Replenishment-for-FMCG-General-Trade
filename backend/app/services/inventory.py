"""Distributor inventory: available-to-promise (ATP) and freshness.

ATP(distributor, sku) = latest snapshot units + sum(inventory_ledger deltas).
Retailer-facing lookups ALWAYS resolve the retailer's mapped distributor; there is no code path
that reads another distributor's stock for a retailer.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import IntelligenceConfig
from app.core.clock import ClockState
from app.core.errors import NotFoundError
from app.db.models import InventoryLedger, InventorySnapshot, Product, Retailer
from app.ingestion.validate import derive_stock_status


@dataclass(frozen=True)
class InventoryView:
    distributor_id: str
    sku_id: str
    snapshot_units: int
    reserved_units: int  # units committed by confirmed prototype orders since the snapshot
    atp_units: int
    stock_status: str  # derived from ATP
    snapshot_date: date | None
    business_date: date
    age_days: int | None
    freshness: str  # FRESH | STALE | AHEAD_OF_CLOCK | MISSING
    is_fresh: bool
    disclosure: str

    def as_dict(self) -> dict:
        d = asdict(self)
        d["snapshot_date"] = self.snapshot_date.isoformat() if self.snapshot_date else None
        d["business_date"] = self.business_date.isoformat()
        return d


def _latest_snapshots(session: Session, distributor_id: str, sku_ids: list[str] | None = None
                      ) -> dict[str, InventorySnapshot]:
    stmt = select(InventorySnapshot).where(InventorySnapshot.distributor_id == distributor_id)
    if sku_ids is not None:
        stmt = stmt.where(InventorySnapshot.sku_id.in_(sku_ids))
    latest: dict[str, InventorySnapshot] = {}
    for row in session.scalars(stmt.order_by(InventorySnapshot.snapshot_date)):
        latest[row.sku_id] = row
    return latest


def _ledger_sums(session: Session, distributor_id: str, sku_ids: list[str] | None = None) -> dict[str, int]:
    stmt = (select(InventoryLedger.sku_id, func.coalesce(func.sum(InventoryLedger.delta_units), 0))
            .where(InventoryLedger.distributor_id == distributor_id).group_by(InventoryLedger.sku_id))
    if sku_ids is not None:
        stmt = stmt.where(InventoryLedger.sku_id.in_(sku_ids))
    return {sku: int(total) for sku, total in session.execute(stmt)}


def _build_view(distributor_id: str, sku_id: str, snap: InventorySnapshot | None, ledger: int,
                clock: ClockState, cfg: IntelligenceConfig) -> InventoryView:
    max_age = int(cfg.require("inventory.max_age_days"))
    low_max = int(cfg.require("inventory.low_stock_max_units"))
    bd = clock.business_date
    if snap is None:
        return InventoryView(distributor_id, sku_id, 0, 0, 0, derive_stock_status(0, low_max), None, bd, None,
                             "MISSING", False,
                             f"No stock record exists for this product at {distributor_id}; it is treated as unavailable.")
    reserved = -ledger
    atp = max(snap.available_units + ledger, 0)
    status = derive_stock_status(atp, low_max)
    age = (bd - snap.snapshot_date).days
    when = snap.snapshot_date.strftime("%d %b %Y")
    if age < 0:
        freshness, fresh = "AHEAD_OF_CLOCK", False
        disclosure = (f"The stock record is dated {when}, after the business date. It cannot be relied on for "
                      "this date.")
    elif age <= max_age:
        freshness, fresh = "FRESH", True
        disclosure = f"{distributor_id} stock as per its update on {when}: {atp} units available."
    else:
        freshness, fresh = "STALE", False
        disclosure = (f"As per {distributor_id}'s last stock update on {when} ({age} days ago), {atp} units were "
                      "available. This is not live stock and will be confirmed by the distributor before dispatch.")
    return InventoryView(distributor_id, sku_id, snap.available_units, reserved, atp, status, snap.snapshot_date,
                         bd, age, freshness, fresh, disclosure)


def get_inventory(session: Session, clock: ClockState, cfg: IntelligenceConfig, distributor_id: str,
                  sku_id: str) -> InventoryView:
    snap = _latest_snapshots(session, distributor_id, [sku_id]).get(sku_id)
    ledger = _ledger_sums(session, distributor_id, [sku_id]).get(sku_id, 0)
    return _build_view(distributor_id, sku_id, snap, ledger, clock, cfg)


def get_inventory_for_retailer(session: Session, clock: ClockState, cfg: IntelligenceConfig, retailer_id: str,
                               sku_id: str) -> InventoryView:
    retailer = session.get(Retailer, retailer_id)
    if retailer is None:
        raise NotFoundError(f"Retailer {retailer_id} not found")
    if session.get(Product, sku_id) is None:
        raise NotFoundError(f"Product {sku_id} not found")
    return get_inventory(session, clock, cfg, retailer.distributor_id, sku_id)


def list_distributor_inventory(session: Session, clock: ClockState, cfg: IntelligenceConfig,
                               distributor_id: str) -> list[InventoryView]:
    snaps = _latest_snapshots(session, distributor_id)
    ledger = _ledger_sums(session, distributor_id)
    skus = sorted(set(snaps) | {p for p in session.scalars(select(Product.sku_id))})
    return [_build_view(distributor_id, s, snaps.get(s), ledger.get(s, 0), clock, cfg) for s in skus]
