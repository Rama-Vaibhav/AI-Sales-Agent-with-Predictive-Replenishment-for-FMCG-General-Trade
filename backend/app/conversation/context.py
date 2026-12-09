"""Call context (docs/04 §4.3), frozen into call_sessions.context_snapshot at dial time.

It is revealed to the agent only after identity verification. It never contains the contact token, estimated
monthly sales or any other retailer's data. Predictions are hypotheses to check with the retailer, never facts
about their shelf.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import IntelligenceConfig
from app.core.clock import ClockState
from app.db.models import (
    AssortmentOpportunity,
    CallbackTask,
    Complaint,
    NextBestAction,
    Product,
    PurchaseHistorySnapshot,
    ReplenishmentPrediction,
    Retailer,
)
from app.domain.enums import CallbackStatus, CaseStatus, ReplenishmentStatus
from app.services.inventory import list_distributor_inventory
from app.services.orders import label, unit_word

OPPORTUNITY = (ReplenishmentStatus.OVERDUE, ReplenishmentStatus.DUE_FOR_REORDER,
               ReplenishmentStatus.APPROACHING_REORDER, ReplenishmentStatus.INVENTORY_CONSTRAINED)
RULES = ("Never claim to know shelf stock. Billing prices only. No discounts. At most one cross-sell. "
         "Never promise delivery dates.")


def _status_rank(p: ReplenishmentPrediction) -> tuple:
    return (p.days_until_due if p.days_until_due is not None else 999, p.sku_id)


def build_call_context(session: Session, clock: ClockState, cfg: IntelligenceConfig, retailer_id: str,
                       nba: NextBestAction | None) -> dict:
    r = session.get(Retailer, retailer_id)
    pref = r.preferences
    products = {p.sku_id: p for p in session.scalars(select(Product))}
    stock = {v.sku_id: v for v in list_distributor_inventory(session, clock, cfg, r.distributor_id)}
    preds = sorted(session.scalars(select(ReplenishmentPrediction).where(
        ReplenishmentPrediction.retailer_id == retailer_id, ReplenishmentPrediction.is_current.is_(True))),
        key=_status_rank)
    snaps = {s.sku_id: s for s in session.scalars(select(PurchaseHistorySnapshot).where(
        PurchaseHistorySnapshot.retailer_id == retailer_id))}

    opportunities = []
    for p in preds:
        if p.replenishment_status not in OPPORTUNITY:
            continue
        pr = products[p.sku_id]
        view = stock.get(p.sku_id)
        snap = snaps.get(p.sku_id)
        recent = (p.qty_basis or {}).get("recent") or [None]
        last_qty = recent[-1]
        if last_qty is None and snap is not None:
            last_qty = snap.last_qty
        talking = (f"usually orders about every {p.interval_days} days; ask how their stock is first"
                   if p.interval_days else "ask how their stock is first")
        if p.is_lapsed:
            talking = "has not ordered this for a long time; ask whether they still stock it"
        opportunities.append({
            "sku_id": p.sku_id, "product": label(pr), "selling_unit": pr.selling_unit,
            "last_order": {"date": p.last_order_date.isoformat() if p.last_order_date else None, "qty": last_qty},
            "previous_qty": snap.prev_qty if snap else None,
            "interval_days": p.interval_days,
            "expected_reorder_date": p.expected_reorder_date.isoformat() if p.expected_reorder_date else None,
            "status": p.replenishment_status.value, "timing_status": p.timing_status.value,
            "days_late": -p.days_until_due if p.days_until_due is not None and p.days_until_due < 0 else 0,
            "suggested_qty": p.suggested_qty, "fulfillable_qty": p.fulfillable_qty,
            "confidence": p.confidence_level.value, "atp": view.atp_units if view else 0,
            "billing_price_inr": str(pr.billing_price_inr), "is_lapsed": p.is_lapsed, "talking_point": talking,
        })

    cross = None
    ao = session.scalars(select(AssortmentOpportunity).where(
        AssortmentOpportunity.retailer_id == retailer_id, AssortmentOpportunity.is_current.is_(True))
        .order_by(AssortmentOpportunity.rank)).first()
    if ao is not None:
        pr = products[ao.sku_id]
        view = stock.get(ao.sku_id)
        cross = {"sku_id": ao.sku_id, "product": label(pr), "kind": ao.kind.value, "reason": ao.rationale,
                 "trial_qty": ao.suggested_qty, "selling_unit": pr.selling_unit,
                 "unit_word": unit_word(pr, ao.suggested_qty or 2),
                 "atp": view.atp_units if view else 0, "billing_price_inr": str(pr.billing_price_inr)}

    frequent = sorted(snaps.values(), key=lambda s: (-s.avg_monthly_qty, s.sku_id))[:3]
    complaints = [{"id": c.id, "category": c.category.value} for c in session.scalars(select(Complaint).where(
        Complaint.retailer_id == retailer_id, Complaint.status == CaseStatus.OPEN))]
    callbacks = [{"id": c.id, "scheduled_for": c.scheduled_for.isoformat()} for c in session.scalars(
        select(CallbackTask).where(CallbackTask.retailer_id == retailer_id,
                                   CallbackTask.status == CallbackStatus.PENDING))]
    any_view = next(iter(stock.values()), None)
    return {
        "retailer": {"display_name": r.name, "city": r.city, "language": pref.preferred_language if pref else
                     r.preferred_language, "segment": r.segment, "outlet_type": r.outlet_type,
                     "calling_window": pref.calling_window_text if pref else None,
                     "preferred_brands": [b.brand for b in r.preferred_brands]},
        "distributor_id": r.distributor_id,
        "business_date": clock.business_date.isoformat(),
        "inventory_basis": {"snapshot_date": any_view.snapshot_date.isoformat() if any_view and any_view.snapshot_date
                            else None, "fresh": bool(any_view and any_view.is_fresh),
                            "disclosure": any_view.disclosure if any_view else None},
        "nba": None if nba is None else {"id": nba.id, "action": nba.action.value, "objectives": nba.objectives,
                                         "why": nba.explanation, "priority_tier": nba.priority_tier},
        "replenishment_opportunities": opportunities[:6],
        "cross_sell_candidate": cross,
        "frequent_products": [label(products[s.sku_id]) for s in frequent],
        "open_items": {"complaints": complaints, "callbacks": callbacks},
        "rules_reminder": RULES,
        "data_note": "Synthetic prototype data; not Marico data.",
    }
