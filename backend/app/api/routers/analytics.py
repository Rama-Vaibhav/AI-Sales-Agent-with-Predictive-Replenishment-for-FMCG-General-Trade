"""Analytics, computed from stored records on every request. Nothing here is hardcoded or estimated.

Every figure says where it comes from:
* "workbook data": loaded from the synthetic workbook as is;
* "computed from workbook data": derived by the replenishment / next-best-action engines;
* "prototype activity": produced by simulated calls and orders in this prototype (starts at zero).
Replenishment and call-queue breakdowns live at /intelligence/replenishment/summary and
/intelligence/next-best-actions/summary.
"""
from __future__ import annotations

from collections import Counter
from decimal import Decimal

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_cfg, get_clock_state, get_db
from app.config import IntelligenceConfig
from app.core.clock import ClockState
from app.db.models import (
    CallbackTask,
    CallSession,
    CallStateTransition,
    Complaint,
    Distributor,
    Escalation,
    NextBestAction,
    Order,
    OrderDraft,
    OrderDraftItem,
    OrderItem,
    Product,
    RecommendationFeedback,
    ReplenishmentPrediction,
    Retailer,
)
from app.domain.enums import (
    CallbackStatus,
    CallState,
    CaseStatus,
    FeedbackOutcome,
    NbaStatus,
    OrderStatus,
    ReplenishmentStatus,
)
from app.intelligence import manager
from app.services.dnc import effective_dnc_map
from app.services.inventory import list_distributor_inventory

router = APIRouter(prefix="/analytics", tags=["analytics"])

WORKBOOK, COMPUTED, PROTOTYPE = "workbook data", "computed from workbook data", "prototype activity"
ZERO = Decimal("0.00")


def _tile(key: str, label: str, value, source: str, definition: str, unit: str | None = None) -> dict:
    if isinstance(value, Decimal):
        value = str(value.quantize(Decimal("0.01")))
    return {"key": key, "label": label, "value": value, "unit": unit, "source": source, "definition": definition}


def _ratio(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


def _answered_call_ids(db: Session) -> set[str]:
    return set(db.scalars(select(CallStateTransition.call_id).where(
        CallStateTransition.to_state == CallState.RETAILER_IDENTIFICATION.value)))


@router.get("/overview")
def overview(db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state),
             cfg: IntelligenceConfig = Depends(get_cfg)):
    manager.ensure_current(db, clock, cfg)
    retailers = db.scalar(select(func.count()).select_from(Retailer)) or 0
    distributors = db.scalar(select(func.count()).select_from(Distributor)) or 0
    skus = db.scalar(select(func.count()).select_from(Product)) or 0
    dnc = sum(1 for s in effective_dnc_map(db).values() if s.is_dnc)
    sections = Counter(n.eligibility.get("queue_section", "no_action") for n in
                       db.scalars(select(NextBestAction).where(NextBestAction.status == NbaStatus.CURRENT)))
    opp = db.scalars(select(ReplenishmentPrediction).where(
        ReplenishmentPrediction.is_current.is_(True),
        ReplenishmentPrediction.replenishment_status.notin_([ReplenishmentStatus.NOT_DUE,
                                                             ReplenishmentStatus.INSUFFICIENT_DATA]))).all()
    fulfillable = sum((p.fulfillable_value_inr or ZERO for p in opp), ZERO)

    calls = list(db.scalars(select(CallSession)))
    answered = _answered_call_ids(db)
    verified = [c for c in calls if c.verified_at is not None]
    completed = [c for c in calls if c.state == CallState.CALL_COMPLETED]
    orders = list(db.scalars(select(Order).where(Order.status == OrderStatus.CONFIRMED)))
    value = sum((o.total_inr for o in orders), ZERO)
    calls_with_order = {o.call_id for o in orders if o.call_id}
    verified_ids = {c.call_id for c in verified}
    callbacks = db.scalar(select(func.count()).select_from(CallbackTask).where(
        CallbackTask.status == CallbackStatus.PENDING)) or 0
    complaints = db.scalar(select(func.count()).select_from(Complaint).where(Complaint.status == CaseStatus.OPEN)) or 0
    escalations = db.scalar(select(func.count()).select_from(Escalation).where(
        Escalation.status == CaseStatus.OPEN)) or 0

    tiles = [
        _tile("retailers", "Retailers", retailers, WORKBOOK, "Rows in the retailer master."),
        _tile("distributors", "Distributors", distributors, WORKBOOK, "Distinct distributors mapped to retailers."),
        _tile("skus", "SKUs", skus, WORKBOOK, "Products in the catalogue."),
        _tile("dnc_retailers", "Do-not-call retailers", dnc, WORKBOOK,
              "Retailers whose latest do-not-call entry is active: the workbook flag plus opt-outs from calls."),
        _tile("call_now", "Eligible to call now", sections.get("call_now", 0), COMPUTED,
              "Current next-best actions in the 'Call now' section at the business time shown."),
        _tile("opportunity_value", "Replenishment value fulfillable now", fulfillable, COMPUTED,
              "Billing value of suggested quantities the mapped distributor can supply, over current "
              "replenishment opportunities.", "INR"),
        _tile("calls_attempted", "Calls attempted", len(calls), PROTOTYPE, "Simulated calls started."),
        _tile("calls_answered", "Calls answered", len(answered), PROTOTYPE,
              "Simulated calls that were picked up."),
        _tile("calls_verified", "Identity verified", len(verified), PROTOTYPE,
              "Calls where the retailer confirmed who they are."),
        _tile("calls_completed", "Calls completed", len(completed), PROTOTYPE,
              "Calls that ended normally (not failed)."),
        _tile("orders", "Confirmed orders", len(orders), PROTOTYPE, "Orders confirmed by the retailer, not cancelled."),
        _tile("conversion", "Conversion", _ratio(len(calls_with_order & verified_ids), len(verified)), PROTOTYPE,
              "Share of identity-verified calls that ended with at least one confirmed order.", "ratio"),
        _tile("order_value", "Order value", value, PROTOTYPE, "Sum of confirmed order totals at billing price.", "INR"),
        _tile("aov", "Average order value", (value / len(orders)) if orders else None, PROTOTYPE,
              "Order value divided by confirmed orders.", "INR"),
        _tile("callbacks_pending", "Callbacks pending", callbacks, PROTOTYPE, "Callback tasks not yet done."),
        _tile("complaints_open", "Open complaints", complaints, PROTOTYPE, "Complaints not yet resolved."),
        _tile("escalations_open", "Open escalations", escalations, PROTOTYPE, "Hand-overs to a person not yet resolved."),
    ]
    return {"business_now": clock.now.isoformat(), "business_date": clock.business_date.isoformat(),
            "tiles": tiles, "note": "Synthetic challenge data; prototype activity comes from simulated calls."}


@router.get("/funnel")
def funnel(db: Session = Depends(get_db)):
    """Call funnel, outcomes, languages and engines from stored calls."""
    calls = list(db.scalars(select(CallSession)))
    answered = _answered_call_ids(db)
    drafts = list(db.scalars(select(OrderDraft).where(OrderDraft.call_id.is_not(None))))
    with_lines = {d.call_id for d in drafts if db.scalar(
        select(func.count()).select_from(OrderDraftItem).where(OrderDraftItem.draft_id == d.id))}
    read_back = {d.call_id for d in drafts if d.last_summary_version is not None}
    confirmed = set(db.scalars(select(Order.call_id).where(Order.status == OrderStatus.CONFIRMED,
                                                           Order.call_id.is_not(None))))
    stages = [
        {"key": "started", "label": "Calls started", "count": len(calls)},
        {"key": "answered", "label": "Answered", "count": len(answered)},
        {"key": "verified", "label": "Identity verified", "count": sum(c.verified_at is not None for c in calls)},
        {"key": "lines", "label": "Order lines captured", "count": len(with_lines)},
        {"key": "read_back", "label": "Order read back", "count": len(read_back)},
        {"key": "confirmed", "label": "Order confirmed", "count": len(confirmed)},
    ]
    return {
        "source": PROTOTYPE,
        "stages": stages,
        "outcomes": dict(sorted(Counter(c.outcome.value if c.outcome else "IN_PROGRESS" for c in calls).items())),
        "languages": dict(sorted(Counter(c.language_initial for c in calls).items())),
        "engines": dict(sorted(Counter(c.llm_provider or "-" for c in calls).items())),
    }


@router.get("/distributors")
def distributors(db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state),
                 cfg: IntelligenceConfig = Depends(get_cfg)):
    """Per distributor: stock position (snapshot, reserved by confirmed orders, ATP), orders and open opportunity."""
    manager.ensure_current(db, clock, cfg)
    retailer_dist = dict(db.execute(select(Retailer.retailer_id, Retailer.distributor_id)).all())
    opp_value: Counter = Counter()
    for p in db.scalars(select(ReplenishmentPrediction).where(
            ReplenishmentPrediction.is_current.is_(True),
            ReplenishmentPrediction.replenishment_status.notin_([ReplenishmentStatus.NOT_DUE,
                                                                 ReplenishmentStatus.INSUFFICIENT_DATA]))):
        opp_value[retailer_dist.get(p.retailer_id)] += p.fulfillable_value_inr or ZERO
    rows = []
    for d in db.scalars(select(Distributor).order_by(Distributor.distributor_id)):
        inv = [v for v in list_distributor_inventory(db, clock, cfg, d.distributor_id) if v.freshness != "MISSING"]
        snapshot = sum(v.snapshot_units for v in inv)
        reserved = sum(v.reserved_units for v in inv)
        orders = list(db.scalars(select(Order).where(Order.distributor_id == d.distributor_id,
                                                     Order.status == OrderStatus.CONFIRMED)))
        rows.append({
            "distributor_id": d.distributor_id,
            "retailers": sum(1 for x in retailer_dist.values() if x == d.distributor_id),
            "skus_stocked": len(inv),
            "skus_in_stock": sum(v.atp_units > 0 for v in inv),
            "skus_out_of_stock": sum(v.atp_units == 0 for v in inv),
            "snapshot_units": snapshot,
            "reserved_units": reserved,
            "atp_units": sum(v.atp_units for v in inv),
            "utilisation": _ratio(reserved, snapshot),
            "confirmed_orders": len(orders),
            "order_value_inr": str(sum((o.total_inr for o in orders), ZERO)),
            "fulfillable_opportunity_inr": str(Decimal(opp_value.get(d.distributor_id, ZERO)).quantize(
                Decimal("0.01"))),
        })
    return {"business_date": clock.business_date.isoformat(), "distributors": rows,
            "definitions": {
                "snapshot_units": "Units in the distributor's latest stock snapshot (workbook data).",
                "reserved_units": "Units committed by confirmed prototype orders since that snapshot.",
                "utilisation": "reserved_units / snapshot_units.",
                "fulfillable_opportunity_inr": "Billing value of current replenishment suggestions this "
                                               "distributor can supply (computed from workbook data)."}}


@router.get("/recommendations")
def recommendations(db: Session = Depends(get_db)):
    """How suggestions were received on calls, and where confirmed order lines came from."""
    fb = Counter((f.kind.value, f.outcome.value) for f in db.scalars(select(RecommendationFeedback)))
    kinds = sorted({k for k, _ in fb})
    by_kind = []
    for k in kinds:
        counts = {o.value: fb.get((k, o.value), 0) for o in FeedbackOutcome}
        total = sum(counts.values())
        by_kind.append({"kind": k, **counts, "total": total,
                        "acceptance_rate": _ratio(counts["ACCEPTED"], total)})
    confirmed_drafts = select(Order.draft_id).where(Order.status == OrderStatus.CONFIRMED)
    sources: dict[str, dict] = {}
    for item in db.scalars(select(OrderDraftItem).where(OrderDraftItem.draft_id.in_(confirmed_drafts))):
        s = sources.setdefault(item.source, {"source": item.source, "lines": 0, "units": 0, "value_inr": ZERO})
        s["lines"] += 1
        s["units"] += item.quantity_units
        s["value_inr"] += item.line_total_inr
    lines = sorted(({**s, "value_inr": str(s["value_inr"])} for s in sources.values()), key=lambda x: x["source"])
    total_items = db.scalar(select(func.count()).select_from(OrderItem).join(
        Order, Order.order_id == OrderItem.order_id).where(Order.status == OrderStatus.CONFIRMED)) or 0
    return {"source": PROTOTYPE, "feedback": by_kind, "order_lines_by_source": lines,
            "confirmed_order_lines": total_items,
            "definitions": {"acceptance_rate": "ACCEPTED / all recorded reactions for that kind of suggestion.",
                            "DEFERRED": "The retailer said they still have stock or would decide later."}}
