"""Replenishment run manager: loads inputs from the database, runs the pure engine and persists results.

Append-only: each run inserts new prediction rows and flips `is_current` on the rows it replaces.
Rows are never overwritten, so the history of what was predicted (and why) is always available.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import IntelligenceConfig
from app.core.audit import audit
from app.core.clock import ClockState
from app.db.models import (
    IntelligenceRunLog,
    Product,
    PurchaseEvent,
    PurchaseHistorySnapshot,
    ReplenishmentPrediction,
    Retailer,
    RetailerIntelligenceSnapshot,
)
from app.db.types import utcnow
from app.domain.enums import Actor, ReplenishmentStatus, RunKind, RunStatus, RunTrigger, TimingStatus
from app.intelligence.replenishment import PairInput, PredictionResult, predict_pair
from app.services.inventory import InventoryView, list_distributor_inventory

ZERO = Decimal("0.00")


@dataclass
class ReplenishmentRunResult:
    run: IntelligenceRunLog
    results: list[PredictionResult]


def product_label(p: Product) -> str:
    return f"{p.product_name} {p.pack_size_text}"


def build_inputs(session: Session, clock: ClockState, cfg: IntelligenceConfig,
                 retailer_id: str | None = None) -> list[PairInput]:
    r_stmt = select(Retailer)
    if retailer_id:
        r_stmt = r_stmt.where(Retailer.retailer_id == retailer_id)
    retailers = {r.retailer_id: r for r in session.scalars(r_stmt)}
    products = {p.sku_id: p for p in session.scalars(select(Product))}

    snap_stmt = select(PurchaseHistorySnapshot)
    ev_stmt = select(PurchaseEvent)
    if retailer_id:
        snap_stmt = snap_stmt.where(PurchaseHistorySnapshot.retailer_id == retailer_id)
        ev_stmt = ev_stmt.where(PurchaseEvent.retailer_id == retailer_id)
    snaps = {(s.retailer_id, s.sku_id): s for s in session.scalars(snap_stmt)}
    events: dict[tuple[str, str], list[tuple]] = defaultdict(list)
    for e in session.scalars(ev_stmt):
        events[(e.retailer_id, e.sku_id)].append((e.event_date, e.quantity_units))

    inv: dict[str, dict[str, InventoryView]] = {}
    for dist in sorted({r.distributor_id for r in retailers.values()}):
        inv[dist] = {v.sku_id: v for v in list_distributor_inventory(session, clock, cfg, dist)}

    pairs = sorted(set(snaps) | set(events))
    out: list[PairInput] = []
    for rid, sku in pairs:
        r = retailers.get(rid)
        if r is None:
            continue
        p = products[sku]
        s = snaps.get((rid, sku))
        view = inv[r.distributor_id].get(sku)
        out.append(PairInput(
            retailer_id=rid, sku_id=sku, distributor_id=r.distributor_id, product_label=product_label(p),
            selling_unit=p.selling_unit, moq_units=p.moq_units, billing_price=p.billing_price_inr,
            events=tuple(sorted(events.get((rid, sku), []))),
            prev_qty_undated=s.prev_qty if s else None, avg_monthly_qty=s.avg_monthly_qty if s else None,
            retailer_frequency_days=r.preferences.purchase_frequency_days if r.preferences else None,
            atp_units=view.atp_units if view else None, stock_status=view.stock_status if view else None,
            inventory_fresh=view.is_fresh if view else False,
            inventory_snapshot_date=view.snapshot_date if view else None,
            inventory_age_days=view.age_days if view else None,
        ))
    return out


def fingerprint(inputs: list[PairInput], business_date) -> str:
    canon = [[i.retailer_id, i.sku_id, [(d.isoformat(), q) for d, q in i.events], i.prev_qty_undated,
              i.avg_monthly_qty, i.retailer_frequency_days, i.atp_units, i.inventory_fresh] for i in inputs]
    blob = json.dumps({"date": business_date.isoformat(), "pairs": canon}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()


def run_replenishment(session: Session, clock: ClockState, cfg: IntelligenceConfig, *,
                      trigger: RunTrigger = RunTrigger.MANUAL, retailer_id: str | None = None,
                      actor: Actor = Actor.SYSTEM) -> ReplenishmentRunResult:
    """Compute predictions for every pair (or one retailer) and persist them as the current set.

    The caller's session is committed on success. On failure the work is rolled back and a FAILED
    run log is recorded, then the error is re-raised (never swallowed).
    """
    run = IntelligenceRunLog(kind=RunKind.REPLENISHMENT, trigger=trigger, scope=retailer_id or "ALL",
                             business_date=clock.business_date, business_now=clock.now,
                             rule_version=cfg.rule_version, config_hash=cfg.config_hash,
                             status=RunStatus.RUNNING)
    try:
        inputs = build_inputs(session, clock, cfg, retailer_id)
        run.input_fingerprint = fingerprint(inputs, clock.business_date)
        results = [predict_pair(i, clock.business_date, cfg) for i in inputs]
        session.add(run)
        session.flush()

        flip = update(ReplenishmentPrediction).where(ReplenishmentPrediction.is_current.is_(True))
        flip_snap = update(RetailerIntelligenceSnapshot).where(RetailerIntelligenceSnapshot.is_current.is_(True))
        if retailer_id:
            flip = flip.where(ReplenishmentPrediction.retailer_id == retailer_id)
            flip_snap = flip_snap.where(RetailerIntelligenceSnapshot.retailer_id == retailer_id)
        session.execute(flip.values(is_current=False))
        session.execute(flip_snap.values(is_current=False))

        for r in results:
            session.add(ReplenishmentPrediction(
                run_id=run.run_id, retailer_id=r.retailer_id, sku_id=r.sku_id, distributor_id=r.distributor_id,
                last_order_date=r.last_order_date, interval_days=r.interval_days, interval_method=r.interval_method,
                n_observed_intervals=r.n_observed_intervals, expected_reorder_date=r.expected_reorder_date,
                days_since_last_order=r.days_since_last_order, days_until_due=r.days_until_due,
                is_lapsed=r.is_lapsed, suggested_qty=r.suggested_qty, fulfillable_qty=r.fulfillable_qty,
                qty_basis=r.qty_basis, confidence_score=r.confidence_score, confidence_level=r.confidence_level,
                timing_status=r.timing_status, replenishment_status=r.replenishment_status,
                atp_units=r.atp_units, stock_status=r.stock_status, inventory_fresh=r.inventory_fresh,
                opportunity_value_inr=r.opportunity_value, fulfillable_value_inr=r.fulfillable_value,
                explanation=r.explanation, factors=r.factors, rule_version=cfg.rule_version, is_current=True))

        by_retailer: dict[str, list[PredictionResult]] = defaultdict(list)
        for r in results:
            by_retailer[r.retailer_id].append(r)
        r_ids = [retailer_id] if retailer_id else sorted(
            set(by_retailer) | set(session.scalars(select(Retailer.retailer_id))))
        for rid in r_ids:
            session.add(_retailer_snapshot(run.run_id, rid, by_retailer.get(rid, [])))

        run.counts = summarise(results)
        run.status = RunStatus.SUCCESS
        run.finished_at = utcnow()
        audit(session, actor=actor, action="INTELLIGENCE_RUN", entity_type="intelligence_run",
              entity_id=str(run.run_id), payload={"kind": run.kind.value, "trigger": trigger.value,
                                                  "scope": run.scope, "counts": run.counts})
        session.commit()
        return ReplenishmentRunResult(run, results)
    except Exception as exc:
        session.rollback()
        failed = IntelligenceRunLog(kind=RunKind.REPLENISHMENT, trigger=trigger, scope=retailer_id or "ALL",
                                    business_date=clock.business_date, business_now=clock.now,
                                    rule_version=cfg.rule_version, config_hash=cfg.config_hash,
                                    status=RunStatus.FAILED, error=f"{type(exc).__name__}: {exc}",
                                    finished_at=utcnow())
        session.add(failed)
        session.commit()
        raise


def _retailer_snapshot(run_id: int, retailer_id: str, rows: list[PredictionResult]) -> RetailerIntelligenceSnapshot:
    opp = [r for r in rows if r.is_opportunity_status]
    constrained = [r for r in rows if r.replenishment_status == ReplenishmentStatus.INVENTORY_CONSTRAINED]
    ful_value = sum((r.fulfillable_value or ZERO for r in opp), ZERO)
    con_value = sum(((r.opportunity_value or ZERO) - (r.fulfillable_value or ZERO) for r in constrained), ZERO)
    status_counts = Counter(r.replenishment_status.value for r in rows)
    return RetailerIntelligenceSnapshot(
        run_id=run_id, retailer_id=retailer_id, opportunity_count=len(opp),
        due_count=sum(r.timing_status == TimingStatus.DUE_FOR_REORDER for r in rows),
        overdue_count=sum(r.timing_status == TimingStatus.OVERDUE for r in rows),
        constrained_count=len(constrained), fulfillable_value_inr=ful_value, constrained_value_inr=con_value,
        summary={"pairs": len(rows), "status_counts": dict(status_counts),
                 "confidence_counts": dict(Counter(r.confidence_level.value for r in rows))},
        is_current=True)


def summarise(results: list[PredictionResult]) -> dict:
    return {
        "pairs": len(results),
        "replenishment_status": dict(sorted(Counter(r.replenishment_status.value for r in results).items())),
        "timing_status": dict(sorted(Counter(r.timing_status.value for r in results).items())),
        "confidence": dict(sorted(Counter(r.confidence_level.value for r in results).items())),
        "method": dict(sorted(Counter(r.interval_method.value for r in results).items())),
        "constrained_out_of_stock": sum(r.replenishment_status == ReplenishmentStatus.INVENTORY_CONSTRAINED
                                        and (r.atp_units or 0) == 0 for r in results),
        "lapsed": sum(r.is_lapsed for r in results),
        "stale_inventory_pairs": sum(not r.inventory_fresh for r in results),
    }


def latest_run(session: Session, kind: RunKind, *, scope: str | None = "ALL",
               status: RunStatus | None = RunStatus.SUCCESS) -> IntelligenceRunLog | None:
    stmt = select(IntelligenceRunLog).where(IntelligenceRunLog.kind == kind)
    if scope is not None:
        stmt = stmt.where(IntelligenceRunLog.scope == scope)
    if status is not None:
        stmt = stmt.where(IntelligenceRunLog.status == status)
    return session.scalars(stmt.order_by(IntelligenceRunLog.run_id.desc())).first()


def replenishment_is_stale(session: Session, clock: ClockState, cfg: IntelligenceConfig) -> str | None:
    """Why the current predictions no longer match the clock/config, or None if they are current."""
    run = latest_run(session, RunKind.REPLENISHMENT)
    if run is None:
        return "no replenishment run yet"
    if run.business_date != clock.business_date:
        return f"business date changed ({run.business_date} -> {clock.business_date})"
    if run.config_hash != cfg.config_hash:
        return "intelligence config changed"
    return None
