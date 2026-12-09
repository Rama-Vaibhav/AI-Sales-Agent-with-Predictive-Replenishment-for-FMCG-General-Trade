"""NBA run manager: gathers live inputs (predictions, stock, consent, exceptions, contact history),
runs the assortment and NBA engines, and persists append-only results."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from app.config import IntelligenceConfig
from app.core.audit import audit
from app.core.clock import ClockState
from app.db.models import (
    AssortmentOpportunity,
    CallbackTask,
    CallSession,
    Complaint,
    Escalation,
    IntelligenceRunLog,
    NextBestAction,
    Product,
    PurchaseEvent,
    PurchaseHistorySnapshot,
    RecommendationFeedback,
    ReplenishmentPrediction,
    Retailer,
)
from app.db.types import utcnow
from app.domain.enums import (
    Actor,
    CallbackStatus,
    CaseStatus,
    FeedbackOutcome,
    NbaStatus,
    RunKind,
    RunStatus,
    RunTrigger,
)
from app.intelligence.assortment import AssortmentCandidate, PeerStats, StockInfo, candidates_for_retailer
from app.intelligence.nba import CallRecord, NbaDecision, OpportunityIn, RetailerNbaInput, decide_all
from app.intelligence.replenishment_runs import latest_run
from app.services.dnc import effective_dnc_map
from app.services.inventory import list_distributor_inventory


@dataclass
class NbaRunResult:
    run: IntelligenceRunLog
    decisions: dict[str, NbaDecision]
    candidates: dict[str, list[AssortmentCandidate]]


def peer_stats(session: Session) -> PeerStats:
    seg = {r.retailer_id: r.segment for r in session.scalars(select(Retailer))}
    size = Counter(seg.values())
    adopters: Counter = Counter()
    last: dict = defaultdict(list)
    all_last: dict = defaultdict(list)
    for s in session.scalars(select(PurchaseHistorySnapshot)):
        sg = seg.get(s.retailer_id)
        adopters[(sg, s.sku_id)] += 1
        last[(sg, s.sku_id)].append(s.last_qty)
        all_last[s.sku_id].append(s.last_qty)
    return PeerStats(dict(size), dict(adopters), dict(last), dict(all_last))


def build_nba_inputs(session: Session, clock: ClockState, cfg: IntelligenceConfig
                     ) -> tuple[list[RetailerNbaInput], dict[str, list[AssortmentCandidate]], dict[str, list[dict]]]:
    now = clock.now
    retailers = list(session.scalars(select(Retailer).options(
        selectinload(Retailer.preferences), selectinload(Retailer.preferred_brands)).order_by(Retailer.retailer_id)))
    products = list(session.scalars(select(Product)))
    pmap = {p.sku_id: p for p in products}
    stock = {d: {v.sku_id: v for v in list_distributor_inventory(session, clock, cfg, d)}
             for d in sorted({r.distributor_id for r in retailers})}
    dnc = effective_dnc_map(session)
    preds: dict[str, list[ReplenishmentPrediction]] = defaultdict(list)
    for p in session.scalars(select(ReplenishmentPrediction).where(ReplenishmentPrediction.is_current.is_(True))):
        preds[p.retailer_id].append(p)
    bought: dict[str, set[str]] = defaultdict(set)
    for rid, sku in session.execute(select(PurchaseHistorySnapshot.retailer_id, PurchaseHistorySnapshot.sku_id)):
        bought[rid].add(sku)
    for rid, sku in session.execute(select(PurchaseEvent.retailer_id, PurchaseEvent.sku_id)):
        bought[rid].add(sku)
    complaints: dict[str, list[dict]] = defaultdict(list)
    for c in session.scalars(select(Complaint).where(Complaint.status == CaseStatus.OPEN).order_by(Complaint.id)):
        complaints[c.retailer_id].append({"id": c.id, "category": c.category.value, "created": c.business_at})
    blocking = set(cfg.get("nba.blocking_escalation_reasons", []) or [])
    escalations: dict[str, list[dict]] = defaultdict(list)
    for e in session.scalars(select(Escalation).where(Escalation.status == CaseStatus.OPEN).order_by(Escalation.id)):
        if e.reason.value in blocking:
            escalations[e.retailer_id].append({"id": e.id, "reason": e.reason.value, "created": e.business_at})
    callbacks: dict[str, list[dict]] = defaultdict(list)
    for cb in session.scalars(select(CallbackTask).where(CallbackTask.status == CallbackStatus.PENDING)):
        callbacks[cb.retailer_id].append({"id": cb.id, "scheduled_for": cb.scheduled_for.astimezone(now.tzinfo),
                                          "requested_text": cb.requested_text})
    calls: dict[str, list[CallRecord]] = defaultdict(list)
    horizon = now - timedelta(days=8)
    for cs in session.scalars(select(CallSession)):
        at = (cs.business_started_at or cs.started_at).astimezone(now.tzinfo)
        if at >= horizon:
            calls[cs.retailer_id].append(CallRecord(at, cs.outcome.value if cs.outcome else None))
    cooldown = timedelta(days=float(cfg.require("nba.cross_sell_decline_cooldown_days")))
    declined: dict[str, set[str]] = defaultdict(set)
    for f in session.scalars(select(RecommendationFeedback).where(
            RecommendationFeedback.outcome == FeedbackOutcome.DECLINED)):
        at = (f.business_at or f.created_at).astimezone(now.tzinfo)
        if now - cooldown <= at <= now + timedelta(days=1):
            declined[f.retailer_id].add(f.sku_id)
    peers = peer_stats(session)

    inputs, all_candidates, rejected = [], {}, {}
    for r in retailers:
        inv = stock[r.distributor_id]
        opp = []
        for p in preds.get(r.retailer_id, []):
            pr = pmap[p.sku_id]
            view = inv.get(p.sku_id)
            opp.append(OpportunityIn(
                prediction_id=p.id, sku_id=p.sku_id, product_label=f"{pr.product_name} {pr.pack_size_text}",
                timing_status=p.timing_status, days_until_due=p.days_until_due,
                expected_reorder_date=p.expected_reorder_date, is_lapsed=p.is_lapsed, suggested_qty=p.suggested_qty,
                atp_units=view.atp_units if view else 0, inventory_fresh=view.is_fresh if view else False,
                moq=pr.moq_units, billing_price=pr.billing_price_inr, confidence_level=p.confidence_level,
                last_order_date=p.last_order_date))
        pref = r.preferences
        cands, rej = candidates_for_retailer(
            label=pref.cross_sell_label if pref else "No clear opportunity", segment=r.segment,
            bought=bought.get(r.retailer_id, set()), preferred_brands=[b.brand for b in r.preferred_brands],
            products=products, stock={s: StockInfo(v.atp_units, v.stock_status) for s, v in inv.items()},
            peers=peers, declined_skus=declined.get(r.retailer_id, set()))
        all_candidates[r.retailer_id], rejected[r.retailer_id] = cands, rej
        d = dnc.get(r.retailer_id)
        inputs.append(RetailerNbaInput(
            retailer_id=r.retailer_id, name=r.name, city=r.city, segment=r.segment, distributor_id=r.distributor_id,
            window_start=pref.window_start, window_end=pref.window_end, window_text=pref.calling_window_text,
            dnc=bool(d and d.is_dnc), dnc_source=d.source if d else None,
            open_complaints=complaints.get(r.retailer_id, []),
            blocking_escalations=escalations.get(r.retailer_id, []),
            pending_callbacks=callbacks.get(r.retailer_id, []), calls=calls.get(r.retailer_id, []),
            predictions=opp, cross_sell=cands[0] if cands else None))
    return inputs, all_candidates, rejected


def run_nba(session: Session, clock: ClockState, cfg: IntelligenceConfig, *, trigger: RunTrigger = RunTrigger.MANUAL,
            retailer_id: str | None = None, actor: Actor = Actor.SYSTEM) -> NbaRunResult:
    """Decide for every retailer (scores are relative across the estate), persist for the scope."""
    run = IntelligenceRunLog(kind=RunKind.NBA, trigger=trigger, scope=retailer_id or "ALL",
                             business_date=clock.business_date, business_now=clock.now,
                             rule_version=cfg.rule_version, config_hash=cfg.config_hash, status=RunStatus.RUNNING)
    try:
        inputs, candidates, rejected = build_nba_inputs(session, clock, cfg)
        decisions = decide_all(inputs, clock.now, cfg)
        rep = latest_run(session, RunKind.REPLENISHMENT, scope=None)
        run.input_fingerprint = f"replenishment_run:{rep.run_id}" if rep else None
        session.add(run)
        session.flush()
        scope = [retailer_id] if retailer_id else sorted(decisions)

        sup = update(NextBestAction).where(NextBestAction.status == NbaStatus.CURRENT)
        flip_ao = update(AssortmentOpportunity).where(AssortmentOpportunity.is_current.is_(True))
        if retailer_id:
            sup = sup.where(NextBestAction.retailer_id == retailer_id)
            flip_ao = flip_ao.where(AssortmentOpportunity.retailer_id == retailer_id)
        session.execute(sup.values(status=NbaStatus.SUPERSEDED))
        session.execute(flip_ao.values(is_current=False))

        for rid in scope:
            d = decisions[rid]
            elig = dict(d.eligibility)
            elig["queue_section"] = d.queue_section
            elig["cross_sell"] = d.cross_sell
            elig["value"] = {"fulfillable_inr": str(d.fulfillable_value), "opportunity_inr": str(d.opportunity_value)}
            elig["assortment_rejected"] = rejected.get(rid, [])
            session.add(NextBestAction(
                run_id=run.run_id, retailer_id=rid, action=d.action, objectives=d.objectives,
                priority_score=d.priority_score, priority_tier=d.priority_tier,
                recommended_contact_at=d.recommended_contact_at, contact_window=d.contact_window,
                eligibility=elig, score_breakdown=d.score_breakdown,
                supporting_prediction_ids=d.supporting_prediction_ids, exclusion_reasons=d.exclusion_reasons,
                explanation=d.explanation, status=NbaStatus.CURRENT, expires_at=d.expires_at))
            for c in candidates.get(rid, []):
                session.add(AssortmentOpportunity(
                    run_id=run.run_id, retailer_id=rid, sku_id=c.sku_id, kind=c.kind, source_label=c.source_label,
                    rationale=f"{c.rationale} {c.trial_qty_basis}. Stock: {c.stock_status} (ATP {c.atp_units}).",
                    suggested_qty=c.trial_qty, atp_units=c.atp_units, rank=c.rank, is_current=True))

        scoped = [decisions[r] for r in scope]
        run.counts = {
            "retailers": len(scoped),
            "action": dict(sorted(Counter(d.action.value for d in scoped).items())),
            "queue_section": dict(sorted(Counter(d.queue_section for d in scoped).items())),
            "tier": dict(sorted(Counter(d.priority_tier or "-" for d in scoped).items())),
            "cross_sell_objectives": sum(d.cross_sell is not None and d.queue_section in
                                         ("call_now", "scheduled", "callbacks") for d in scoped),
        }
        run.status = RunStatus.SUCCESS
        run.finished_at = utcnow()
        audit(session, actor=actor, action="INTELLIGENCE_RUN", entity_type="intelligence_run",
              entity_id=str(run.run_id), payload={"kind": "NBA", "trigger": trigger.value, "scope": run.scope,
                                                  "counts": run.counts})
        session.commit()
        return NbaRunResult(run, decisions, candidates)
    except Exception as exc:
        session.rollback()
        session.add(IntelligenceRunLog(kind=RunKind.NBA, trigger=trigger, scope=retailer_id or "ALL",
                                       business_date=clock.business_date, business_now=clock.now,
                                       rule_version=cfg.rule_version, config_hash=cfg.config_hash,
                                       status=RunStatus.FAILED, error=f"{type(exc).__name__}: {exc}",
                                       finished_at=utcnow()))
        session.commit()
        raise


def nba_is_stale(session: Session, clock: ClockState, cfg: IntelligenceConfig) -> str | None:
    run = latest_run(session, RunKind.NBA, scope=None)
    if run is None:
        return "no NBA run yet"
    rep = latest_run(session, RunKind.REPLENISHMENT, scope=None)
    if rep is not None and rep.run_id > run.run_id:
        return "predictions changed after the last NBA run"
    if run.business_date != clock.business_date or run.config_hash != cfg.config_hash:
        return "business date or config changed"
    if run.business_now and clock.now < run.business_now.astimezone(clock.now.tzinfo):
        return "business clock moved backwards"
    first_expiry = session.scalar(select(NextBestAction.expires_at).where(NextBestAction.status == NbaStatus.CURRENT)
                                  .order_by(NextBestAction.expires_at).limit(1))
    if first_expiry is not None and first_expiry <= clock.now:
        return "a current action expired (calling window opened or closed)"
    return None
