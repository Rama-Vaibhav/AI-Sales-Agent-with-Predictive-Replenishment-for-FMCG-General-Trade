"""Predictive replenishment, next best action and retailer intelligence endpoints."""
from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_cfg, get_clock_state, get_db
from app.api.schemas import (
    AssortmentOut,
    NbaDetailOut,
    NbaOpportunityOut,
    NbaOut,
    NbaQueueSummaryOut,
    PairDetailOut,
    PredictionOut,
    PredictionPageOut,
    PredictionSummaryOut,
    RunOut,
    RetailerIntelligenceOut,
    RunRequestIn,
)
from app.config import IntelligenceConfig
from app.core.clock import ClockState
from app.core.errors import NotFoundError, ValidationFailed
from app.db.models import (
    AssortmentOpportunity,
    IntelligenceRunLog,
    NextBestAction,
    Product,
    ReplenishmentPrediction,
    Retailer,
    RetailerIntelligenceSnapshot,
)
from app.domain.enums import Actor, NbaAction, NbaStatus, ReplenishmentStatus, RunKind, RunTrigger
from app.intelligence import manager
from app.intelligence.evaluation_runs import latest_evaluation, run_evaluation
from app.intelligence.replenishment_runs import latest_run

router = APIRouter(prefix="/intelligence", tags=["intelligence"])

CONFIDENCE_NOTE = ("Confidence is an evidence score (0-100) mapped to a tier. It ranks evidence quality and is not "
                   "a probability. HIGH requires at least 2 observed repeat-order intervals for the pair.")
ZERO = Decimal("0.00")


def _to_out(p: ReplenishmentPrediction, retailers: dict[str, Retailer], products: dict[str, Product]) -> PredictionOut:
    r, pr = retailers.get(p.retailer_id), products.get(p.sku_id)
    data = {c.key: getattr(p, c.key) for c in ReplenishmentPrediction.__table__.columns}
    for k in ("interval_method", "confidence_level", "timing_status", "replenishment_status"):
        data[k] = data[k].value
    return PredictionOut(**data, retailer_name=r.name if r else None, segment=r.segment if r else None,
                         city=r.city if r else None,
                         product=f"{pr.product_name} {pr.pack_size_text}" if pr else None,
                         brand=pr.brand if pr else None, category=pr.category if pr else None,
                         selling_unit=pr.selling_unit if pr else None)


def _lookups(db: Session) -> tuple[dict[str, Retailer], dict[str, Product]]:
    return ({r.retailer_id: r for r in db.scalars(select(Retailer))},
            {p.sku_id: p for p in db.scalars(select(Product))})


def _run_out(run: IntelligenceRunLog | None) -> RunOut | None:
    if run is None:
        return None
    data = {c.key: getattr(run, c.key) for c in IntelligenceRunLog.__table__.columns}
    data["kind"], data["trigger"], data["status"] = run.kind.value, run.trigger.value, run.status.value
    return RunOut(**data)


@router.get("/runs", response_model=list[RunOut])
def runs(kind: RunKind | None = None, limit: int = Query(50, ge=1, le=500), db: Session = Depends(get_db)):
    stmt = select(IntelligenceRunLog)
    if kind:
        stmt = stmt.where(IntelligenceRunLog.kind == kind)
    return [_run_out(r) for r in db.scalars(stmt.order_by(IntelligenceRunLog.run_id.desc()).limit(limit))]


@router.get("/replenishment", response_model=PredictionPageOut)
def list_predictions(
    distributor_id: str | None = None, segment: str | None = None, brand: str | None = None,
    category: str | None = None, city: str | None = None, status: ReplenishmentStatus | None = None,
    confidence: str | None = None, retailer_id: str | None = None, sku_id: str | None = None,
    opportunities_only: bool = False,
    sort: str = Query("due", pattern="^(due|value|confidence|retailer)$"),
    limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0),
    db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state),
    cfg: IntelligenceConfig = Depends(get_cfg),
):
    manager.ensure_current(db, clock, cfg)
    stmt = (select(ReplenishmentPrediction).join(Retailer, Retailer.retailer_id == ReplenishmentPrediction.retailer_id)
            .join(Product, Product.sku_id == ReplenishmentPrediction.sku_id)
            .where(ReplenishmentPrediction.is_current.is_(True)))
    if distributor_id:
        stmt = stmt.where(ReplenishmentPrediction.distributor_id == distributor_id)
    if segment:
        stmt = stmt.where(Retailer.segment == segment)
    if city:
        stmt = stmt.where(Retailer.city == city)
    if brand:
        stmt = stmt.where(Product.brand == brand)
    if category:
        stmt = stmt.where(Product.category == category)
    if status:
        stmt = stmt.where(ReplenishmentPrediction.replenishment_status == status)
    if confidence:
        stmt = stmt.where(ReplenishmentPrediction.confidence_level == confidence.upper())
    if retailer_id:
        stmt = stmt.where(ReplenishmentPrediction.retailer_id == retailer_id)
    if sku_id:
        stmt = stmt.where(ReplenishmentPrediction.sku_id == sku_id)
    if opportunities_only:
        stmt = stmt.where(ReplenishmentPrediction.replenishment_status.in_([
            ReplenishmentStatus.OVERDUE, ReplenishmentStatus.DUE_FOR_REORDER,
            ReplenishmentStatus.APPROACHING_REORDER, ReplenishmentStatus.INVENTORY_CONSTRAINED]))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    P = ReplenishmentPrediction
    order = {"due": (P.days_until_due.asc(), P.retailer_id, P.sku_id),
             "value": (P.opportunity_value_inr.desc(), P.retailer_id, P.sku_id),
             "confidence": (P.confidence_score.desc(), P.retailer_id, P.sku_id),
             "retailer": (P.retailer_id, P.sku_id)}[sort]
    rows = db.scalars(stmt.order_by(*order).limit(limit).offset(offset)).all()
    retailers, products = _lookups(db)
    return PredictionPageOut(total=total, limit=limit, offset=offset,
                             run=_run_out(latest_run(db, RunKind.REPLENISHMENT, scope=None)),
                             business_date=clock.business_date,
                             items=[_to_out(p, retailers, products) for p in rows])


@router.get("/replenishment/summary", response_model=PredictionSummaryOut)
def prediction_summary(db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state),
                       cfg: IntelligenceConfig = Depends(get_cfg)):
    manager.ensure_current(db, clock, cfg)
    rows = db.scalars(select(ReplenishmentPrediction).where(ReplenishmentPrediction.is_current.is_(True))).all()

    def count(attr):
        out: dict[str, int] = {}
        for r in rows:
            k = getattr(r, attr).value
            out[k] = out.get(k, 0) + 1
        return dict(sorted(out.items()))

    opp = [r for r in rows if r.replenishment_status != ReplenishmentStatus.NOT_DUE
           and r.replenishment_status != ReplenishmentStatus.INSUFFICIENT_DATA]
    constrained = [r for r in rows if r.replenishment_status == ReplenishmentStatus.INVENTORY_CONSTRAINED]
    return PredictionSummaryOut(
        run=_run_out(latest_run(db, RunKind.REPLENISHMENT, scope=None)), business_date=clock.business_date,
        pairs=len(rows), replenishment_status=count("replenishment_status"), timing_status=count("timing_status"),
        confidence=count("confidence_level"), method=count("interval_method"),
        lapsed=sum(r.is_lapsed for r in rows), stale_inventory_pairs=sum(not r.inventory_fresh for r in rows),
        constrained_out_of_stock=sum((r.atp_units or 0) == 0 for r in constrained),
        opportunity_value_inr=sum((r.opportunity_value_inr or ZERO for r in opp), ZERO),
        fulfillable_value_inr=sum((r.fulfillable_value_inr or ZERO for r in opp), ZERO),
        constrained_gap_value_inr=sum(((r.opportunity_value_inr or ZERO) - (r.fulfillable_value_inr or ZERO)
                                       for r in constrained), ZERO),
        confidence_note=CONFIDENCE_NOTE)


@router.post("/replenishment/run", response_model=RunOut)
def trigger_run(body: RunRequestIn | None = None, db: Session = Depends(get_db),
                clock: ClockState = Depends(get_clock_state), cfg: IntelligenceConfig = Depends(get_cfg)):
    retailer_id = body.retailer_id if body else None
    if retailer_id and db.get(Retailer, retailer_id) is None:
        raise NotFoundError(f"Retailer {retailer_id} not found")
    out = manager.refresh(db, clock, cfg, trigger=RunTrigger.MANUAL, retailer_id=retailer_id, actor=Actor.OPERATOR)
    return _run_out(db.get(IntelligenceRunLog, out["replenishment_run_id"]))


@router.get("/replenishment/{retailer_id}", response_model=list[PredictionOut])
def retailer_predictions(retailer_id: str, db: Session = Depends(get_db),
                         clock: ClockState = Depends(get_clock_state), cfg: IntelligenceConfig = Depends(get_cfg)):
    if db.get(Retailer, retailer_id) is None:
        raise NotFoundError(f"Retailer {retailer_id} not found")
    manager.ensure_current(db, clock, cfg)
    rows = db.scalars(select(ReplenishmentPrediction).where(
        ReplenishmentPrediction.retailer_id == retailer_id, ReplenishmentPrediction.is_current.is_(True))
        .order_by(ReplenishmentPrediction.days_until_due, ReplenishmentPrediction.sku_id)).all()
    retailers, products = _lookups(db)
    return [_to_out(p, retailers, products) for p in rows]


@router.get("/replenishment/{retailer_id}/{sku_id}", response_model=PairDetailOut)
def pair_detail(retailer_id: str, sku_id: str, history_limit: int = Query(20, ge=1, le=200),
                db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state),
                cfg: IntelligenceConfig = Depends(get_cfg)):
    if db.get(Retailer, retailer_id) is None or db.get(Product, sku_id) is None:
        raise NotFoundError(f"Retailer {retailer_id} or product {sku_id} not found")
    manager.ensure_current(db, clock, cfg)
    rows = db.scalars(select(ReplenishmentPrediction).where(
        ReplenishmentPrediction.retailer_id == retailer_id, ReplenishmentPrediction.sku_id == sku_id)
        .order_by(ReplenishmentPrediction.id.desc()).limit(history_limit)).all()
    retailers, products = _lookups(db)
    outs = [_to_out(p, retailers, products) for p in rows]
    current = next((o for o in outs if o.is_current), None)
    if current is None and not outs:
        raise NotFoundError(f"No prediction for {retailer_id} x {sku_id}: the retailer has never bought it")
    return PairDetailOut(current=current, history=[o for o in outs if not o.is_current])


@router.get("/evaluation")
def evaluation(db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state),
               cfg: IntelligenceConfig = Depends(get_cfg)):
    manager.ensure_current(db, clock, cfg)
    return latest_evaluation(db) or run_evaluation(db, clock, cfg, trigger=RunTrigger.AUTO_REFRESH)


@router.post("/evaluation/run")
def evaluation_run(db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state),
                   cfg: IntelligenceConfig = Depends(get_cfg)):
    manager.ensure_current(db, clock, cfg)
    if db.scalar(select(func.count()).select_from(ReplenishmentPrediction)) == 0:
        raise ValidationFailed("No predictions to evaluate; ingest the workbook first")
    return run_evaluation(db, clock, cfg, trigger=RunTrigger.MANUAL)


# ============================================================================ next best action
SECTION_ORDER = ["callbacks", "call_now", "scheduled", "constrained", "service", "skipped", "no_action"]
QUEUE_NOTE = ("Gates (DNC, complaints, escalations, callbacks, contact limits, opportunity, calling window) run "
              "before scoring and cannot be overridden by the score. Eligibility is re-checked when a call starts.")


def _nba_out(n: NextBestAction, retailers: dict[str, Retailer], products: dict[str, Product],
             preds: dict[int, ReplenishmentPrediction]) -> NbaOut:
    r = retailers[n.retailer_id]
    opps = []
    for pid in n.supporting_prediction_ids or []:
        p = preds.get(pid)
        if p is None:
            continue
        pr = products[p.sku_id]
        opps.append(NbaOpportunityOut(
            prediction_id=p.id, sku_id=p.sku_id, product=f"{pr.product_name} {pr.pack_size_text}",
            timing_status=p.timing_status.value, replenishment_status=p.replenishment_status.value,
            days_until_due=p.days_until_due, suggested_qty=p.suggested_qty, fulfillable_qty=p.fulfillable_qty,
            atp_units=p.atp_units, confidence_level=p.confidence_level.value, inventory_fresh=p.inventory_fresh))
    section = n.eligibility.get("queue_section", "no_action")
    value = (n.eligibility.get("value") or {}).get("fulfillable_inr")
    return NbaOut(
        id=n.id, run_id=n.run_id, retailer_id=n.retailer_id, retailer_name=r.name, city=r.city, segment=r.segment,
        preferred_language=r.preferred_language, distributor_id=r.distributor_id, action=n.action.value,
        objectives=n.objectives or [], priority_score=n.priority_score, priority_tier=n.priority_tier,
        recommended_contact_at=n.recommended_contact_at, contact_window=n.contact_window, queue_section=section,
        can_start_call=n.action == NbaAction.CALL_NOW and n.status == NbaStatus.CURRENT,
        eligibility=n.eligibility, score_breakdown=n.score_breakdown,
        supporting_prediction_ids=n.supporting_prediction_ids or [], exclusion_reasons=n.exclusion_reasons or [],
        explanation=n.explanation, status=n.status.value, generated_at=n.generated_at, expires_at=n.expires_at,
        cross_sell=n.eligibility.get("cross_sell"), fulfillable_value_inr=Decimal(value) if value else None,
        opportunities=sorted(opps, key=lambda o: (o.days_until_due if o.days_until_due is not None else 999, o.sku_id)))


def _pred_map(db: Session, rows: list[NextBestAction]) -> dict[int, ReplenishmentPrediction]:
    ids = {i for n in rows for i in (n.supporting_prediction_ids or [])}
    if not ids:
        return {}
    return {p.id: p for p in db.scalars(select(ReplenishmentPrediction).where(ReplenishmentPrediction.id.in_(ids)))}


@router.get("/next-best-actions", response_model=list[NbaOut])
def list_nba(section: str | None = None, action: NbaAction | None = None, tier: str | None = None,
             distributor_id: str | None = None, segment: str | None = None, city: str | None = None,
             q: str | None = None, db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state),
             cfg: IntelligenceConfig = Depends(get_cfg)):
    manager.ensure_current(db, clock, cfg)
    stmt = (select(NextBestAction).join(Retailer, Retailer.retailer_id == NextBestAction.retailer_id)
            .where(NextBestAction.status == NbaStatus.CURRENT))
    if action:
        stmt = stmt.where(NextBestAction.action == action)
    if tier:
        stmt = stmt.where(NextBestAction.priority_tier == tier)
    if distributor_id:
        stmt = stmt.where(Retailer.distributor_id == distributor_id)
    if segment:
        stmt = stmt.where(Retailer.segment == segment)
    if city:
        stmt = stmt.where(Retailer.city == city)
    if q:
        stmt = stmt.where(Retailer.name.ilike(f"%{q}%") | Retailer.retailer_id.ilike(f"%{q}%"))
    rows = list(db.scalars(stmt))
    retailers, products = _lookups(db)
    preds = _pred_map(db, rows)
    out = [_nba_out(n, retailers, products, preds) for n in rows]
    if section:
        out = [o for o in out if o.queue_section == section]
    rank = {s: i for i, s in enumerate(SECTION_ORDER)}
    out.sort(key=lambda o: (rank.get(o.queue_section, 99), -(o.priority_score or -1),
                            o.recommended_contact_at.timestamp() if o.recommended_contact_at else 0, o.retailer_id))
    return out


@router.get("/next-best-actions/summary", response_model=NbaQueueSummaryOut)
def nba_summary(db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state),
                cfg: IntelligenceConfig = Depends(get_cfg)):
    manager.ensure_current(db, clock, cfg)
    rows = list(db.scalars(select(NextBestAction).where(NextBestAction.status == NbaStatus.CURRENT)))
    sections = {s: 0 for s in SECTION_ORDER}
    actions: dict[str, int] = {}
    tiers: dict[str, int] = {}
    for n in rows:
        sections[n.eligibility.get("queue_section", "no_action")] += 1
        actions[n.action.value] = actions.get(n.action.value, 0) + 1
        tiers[n.priority_tier or "-"] = tiers.get(n.priority_tier or "-", 0) + 1
    return NbaQueueSummaryOut(run=_run_out(latest_run(db, RunKind.NBA, scope=None)), business_now=clock.now,
                              sections=sections, actions=dict(sorted(actions.items())),
                              tiers=dict(sorted(tiers.items())), note=QUEUE_NOTE)


@router.post("/next-best-actions/run", response_model=RunOut)
def nba_run(body: RunRequestIn | None = None, db: Session = Depends(get_db),
            clock: ClockState = Depends(get_clock_state), cfg: IntelligenceConfig = Depends(get_cfg)):
    retailer_id = body.retailer_id if body else None
    if retailer_id and db.get(Retailer, retailer_id) is None:
        raise NotFoundError(f"Retailer {retailer_id} not found")
    if manager.replenishment_is_stale(db, clock, cfg):
        out = manager.refresh(db, clock, cfg, trigger=RunTrigger.MANUAL, retailer_id=None, actor=Actor.OPERATOR)
    else:
        out = manager.refresh_nba(db, clock, cfg, trigger=RunTrigger.MANUAL, retailer_id=retailer_id,
                                  actor=Actor.OPERATOR)
    return _run_out(db.get(IntelligenceRunLog, out["nba_run_id"]))


@router.get("/next-best-actions/{retailer_id}", response_model=NbaDetailOut)
def nba_detail(retailer_id: str, history_limit: int = Query(20, ge=1, le=200), db: Session = Depends(get_db),
               clock: ClockState = Depends(get_clock_state), cfg: IntelligenceConfig = Depends(get_cfg)):
    if db.get(Retailer, retailer_id) is None:
        raise NotFoundError(f"Retailer {retailer_id} not found")
    manager.ensure_current(db, clock, cfg)
    rows = list(db.scalars(select(NextBestAction).where(NextBestAction.retailer_id == retailer_id)
                           .order_by(NextBestAction.id.desc()).limit(history_limit)))
    retailers, products = _lookups(db)
    preds = _pred_map(db, rows)
    outs = [_nba_out(n, retailers, products, preds) for n in rows]
    return NbaDetailOut(current=next((o for o in outs if o.status == "CURRENT"), None),
                        history=[o for o in outs if o.status != "CURRENT"])


@router.get("/retailers/{retailer_id}", response_model=RetailerIntelligenceOut)
def retailer_intelligence(retailer_id: str, db: Session = Depends(get_db),
                          clock: ClockState = Depends(get_clock_state), cfg: IntelligenceConfig = Depends(get_cfg)):
    if db.get(Retailer, retailer_id) is None:
        raise NotFoundError(f"Retailer {retailer_id} not found")
    manager.ensure_current(db, clock, cfg)
    retailers, products = _lookups(db)
    preds = db.scalars(select(ReplenishmentPrediction).where(
        ReplenishmentPrediction.retailer_id == retailer_id, ReplenishmentPrediction.is_current.is_(True))
        .order_by(ReplenishmentPrediction.days_until_due, ReplenishmentPrediction.sku_id)).all()
    snap = db.scalars(select(RetailerIntelligenceSnapshot).where(
        RetailerIntelligenceSnapshot.retailer_id == retailer_id, RetailerIntelligenceSnapshot.is_current.is_(True))
        .order_by(RetailerIntelligenceSnapshot.id.desc())).first()
    nba = db.scalars(select(NextBestAction).where(NextBestAction.retailer_id == retailer_id,
                                                  NextBestAction.status == NbaStatus.CURRENT)).first()
    ao = db.scalars(select(AssortmentOpportunity).where(AssortmentOpportunity.retailer_id == retailer_id,
                                                        AssortmentOpportunity.is_current.is_(True))
                    .order_by(AssortmentOpportunity.rank)).all()
    return RetailerIntelligenceOut(
        retailer_id=retailer_id, business_date=clock.business_date,
        snapshot=None if snap is None else {
            "run_id": snap.run_id, "opportunity_count": snap.opportunity_count, "due_count": snap.due_count,
            "overdue_count": snap.overdue_count, "constrained_count": snap.constrained_count,
            "fulfillable_value_inr": str(snap.fulfillable_value_inr),
            "constrained_value_inr": str(snap.constrained_value_inr), "summary": snap.summary},
        predictions=[_to_out(p, retailers, products) for p in preds],
        next_best_action=_nba_out(nba, retailers, products, _pred_map(db, [nba])) if nba else None,
        assortment_opportunities=[AssortmentOut(
            id=a.id, sku_id=a.sku_id, product=f"{products[a.sku_id].product_name} {products[a.sku_id].pack_size_text}",
            kind=a.kind.value, source_label=a.source_label, rationale=a.rationale, suggested_qty=a.suggested_qty,
            atp_units=a.atp_units, rank=a.rank) for a in ao])
