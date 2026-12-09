"""Runs the evaluation harness against stored data and persists the results."""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import IntelligenceConfig
from app.core.audit import audit
from app.core.clock import ClockState
from app.db.models import (
    IntelligenceRunLog,
    PurchaseEvent,
    PurchaseHistorySnapshot,
    ReplenishmentPrediction,
    ReplenishmentPredictionEvaluation,
    RetailerPreference,
)
from app.db.types import utcnow
from app.domain.enums import Actor, RunKind, RunStatus, RunTrigger
from app.intelligence import evaluation as ev


def current_prediction_rows(session: Session) -> list[dict]:
    freq = {rid: f for rid, f in session.execute(select(RetailerPreference.retailer_id, RetailerPreference.purchase_frequency_days))}
    rows = []
    for p in session.scalars(select(ReplenishmentPrediction).where(ReplenishmentPrediction.is_current.is_(True))):
        rows.append({"interval_days": p.interval_days, "days_since_last_order": p.days_since_last_order,
                     "retailer_frequency_days": freq.get(p.retailer_id),
                     "replenishment_status": p.replenishment_status.value, "timing_status": p.timing_status.value,
                     "confidence_level": p.confidence_level.value, "interval_method": p.interval_method.value,
                     "is_lapsed": p.is_lapsed})
    return rows


def run_evaluation(session: Session, clock: ClockState, cfg: IntelligenceConfig, *,
                   trigger: RunTrigger = RunTrigger.MANUAL) -> dict:
    run = IntelligenceRunLog(kind=RunKind.EVALUATION, trigger=trigger, scope="ALL",
                             business_date=clock.business_date, business_now=clock.now,
                             rule_version=cfg.rule_version, config_hash=cfg.config_hash, status=RunStatus.RUNNING)
    session.add(run)
    session.flush()

    snaps = list(session.scalars(select(PurchaseHistorySnapshot)))
    qty = ev.quantity_backtest([ev.QtyRow(s.prev_qty, s.last_qty, s.avg_monthly_qty) for s in snaps])

    pairs: dict[tuple[str, str], list[tuple[date, int]]] = defaultdict(list)
    for e in session.scalars(select(PurchaseEvent)):
        pairs[(e.retailer_id, e.sku_id)].append((e.event_date, e.quantity_units))
    avg = {(s.retailer_id, s.sku_id): s.avg_monthly_qty for s in snaps}
    freq = {rid: f for rid, f in session.execute(select(RetailerPreference.retailer_id, RetailerPreference.purchase_frequency_days))}
    timing = ev.timing_backtest(dict(pairs), avg, freq, cfg)
    diag = ev.diagnostics(current_prediction_rows(session))

    for kind, metrics in (("BACKTEST_QTY", qty), ("BACKTEST_TIMING", timing), ("DIAGNOSTICS", diag)):
        session.add(ReplenishmentPredictionEvaluation(run_id=run.run_id, evaluation_type=kind, metrics=metrics))
    run.status = RunStatus.SUCCESS
    run.finished_at = utcnow()
    run.counts = {"qty_rows": qty.get("n", 0), "timing_eligible_pairs": timing["eligible_pairs"],
                  "timing_predictions": timing["predictions"]}
    audit(session, actor=Actor.SYSTEM, action="INTELLIGENCE_RUN", entity_type="intelligence_run",
          entity_id=str(run.run_id), payload={"kind": "EVALUATION", "counts": run.counts})
    session.commit()
    return {"run_id": run.run_id, "quantity_backtest": qty, "timing_backtest": timing, "diagnostics": diag,
            "outcome_checks": outcome_summary(session)}


def outcome_summary(session: Session) -> dict:
    rows = list(session.scalars(select(ReplenishmentPredictionEvaluation)
                                .where(ReplenishmentPredictionEvaluation.evaluation_type == "OUTCOME")
                                .order_by(ReplenishmentPredictionEvaluation.id)))
    return {
        "label": "PROTOTYPE_OUTCOME_CHECK (not accuracy: orders were prompted by our own calls)",
        "count": len(rows),
        "rows": [{"retailer_id": r.retailer_id, "sku_id": r.sku_id, "predicted_date": r.predicted_date,
                  "actual_date": r.actual_date, "error_days": r.error_days, "predicted_qty": r.predicted_qty,
                  "actual_qty": r.actual_qty, "qty_error": r.qty_error} for r in rows],
    }


def latest_evaluation(session: Session) -> dict | None:
    run = session.scalars(select(IntelligenceRunLog).where(IntelligenceRunLog.kind == RunKind.EVALUATION,
                                                           IntelligenceRunLog.status == RunStatus.SUCCESS)
                          .order_by(IntelligenceRunLog.run_id.desc())).first()
    if run is None:
        return None
    rows = {r.evaluation_type: r.metrics for r in session.scalars(
        select(ReplenishmentPredictionEvaluation).where(ReplenishmentPredictionEvaluation.run_id == run.run_id))}
    return {"run_id": run.run_id, "business_date": run.business_date, "created_at": run.started_at,
            "quantity_backtest": rows.get("BACKTEST_QTY"), "timing_backtest": rows.get("BACKTEST_TIMING"),
            "diagnostics": rows.get("DIAGNOSTICS"), "outcome_checks": outcome_summary(session)}


def record_outcome_checks(session: Session, *, retailer_id: str, order_date: date,
                          lines: list[tuple[str, int]]) -> None:
    """Called inside the order-confirmation transaction, before predictions are re-run."""
    for sku_id, qty in lines:
        pred = session.scalars(select(ReplenishmentPrediction).where(
            ReplenishmentPrediction.retailer_id == retailer_id, ReplenishmentPrediction.sku_id == sku_id,
            ReplenishmentPrediction.is_current.is_(True))).first()
        check = ev.outcome_check(pred.expected_reorder_date if pred else None,
                                 pred.suggested_qty if pred else None, order_date, qty)
        session.add(ReplenishmentPredictionEvaluation(
            evaluation_type="OUTCOME", retailer_id=retailer_id, sku_id=sku_id,
            prediction_id=pred.id if pred else None, method=pred.interval_method.value if pred else None,
            predicted_date=pred.expected_reorder_date if pred else None, actual_date=order_date,
            error_days=check["error_days"], predicted_qty=pred.suggested_qty if pred else None,
            actual_qty=qty, qty_error=check["qty_error"], metrics=check))


def render_evaluation_report(result: dict) -> str:
    q, t, d = result["quantity_backtest"], result["timing_backtest"], result["diagnostics"]
    o = result["outcome_checks"]
    lines = [
        "# Replenishment evaluation report",
        "",
        f"Generated by `uv run python -m app.cli evaluate` (evaluation run {result['run_id']}). "
        "All figures are computed from the stored workbook data and prototype activity. Synthetic data: "
        "nothing here is a statement about Marico's real business.",
        "",
        "## 1. Quantity backtest (one step, no look-ahead)",
        "",
        f"Target: the workbook's last order quantity, for {q['n']} retailer x SKU pairs.",
        "",
        "| Predictor | MAE (units) | MAPE |",
        "|---|---:|---:|",
        f"| Engine rule using only earlier data (= previous quantity) | {q['engine_rule_previous_qty']['mae_units']} | "
        f"{q['engine_rule_previous_qty']['mape_pct']}% |",
        f"| Naive baseline: global mean of previous quantities ({q['baseline_global_mean']['value']}) | "
        f"{q['baseline_global_mean']['mae_units']} | {q['baseline_global_mean']['mape_pct']}% |",
        f"| Average monthly quantity (caveat: may leak the target, DQ08) | "
        f"{q['average_monthly_qty_as_predictor']['mae_units']} | {q['average_monthly_qty_as_predictor']['mape_pct']}% |",
        "",
        "## 2. Timing backtest (rolling origin)",
        "",
        f"Pairs considered: {t['pairs_considered']}. Eligible pairs (>= {t['min_dated_occasions']} dated order "
        f"occasions): **{t['eligible_pairs']}**. Predictions scored: {t['predictions']}.",
        "",
    ]
    if t["eligible_pairs"] == 0:
        lines += [f"> {t['note']}", ""]
    else:
        lines += [f"MAE {t['mae_days']} days · median absolute error {t['median_abs_error_days']} days · "
                  f"within ±3 days {t['within_3_days_pct']}%.", ""]
    lines += [
        "## 3. Diagnostics (current predictions)",
        "",
        f"- Interval (days): min {d['interval_days']['min']}, median {d['interval_days']['median']}, "
        f"max {d['interval_days']['max']}." if d.get("interval_days") else "- No intervals.",
        f"- Days since last order ÷ interval: {d['days_since_over_interval']}.",
        f"- Pairs older than the retailer's overall Purchase_Frequency_Days: "
        f"{d['pairs_older_than_retailer_frequency_pct']}%. {d['interpretation']}",
        f"- Method: {d['method']}.",
        f"- Replenishment status: {d['replenishment_status']}.",
        f"- Confidence: {d['confidence']}. (An evidence score, not a probability. HIGH needs >= 2 observed "
        "repeat-order intervals per pair.)",
        f"- Lapsed pairs: {d['lapsed']}.",
        "",
        "## 4. Prototype outcome checks",
        "",
        f"{o['count']} order line(s) compared with the prediction current at confirmation time. These are prompted "
        "by our own calls, so they are not organic reorders and are not reported as accuracy.",
        "",
        "## Conclusion",
        "",
        "The data has one dated order per pair, so it cannot justify training a predictive model or claiming "
        "timing accuracy. The explainable rule-based baseline is kept; the backtest harness is unit-tested on "
        "labelled fixtures and is ready for real transaction history.",
        "",
    ]
    return "\n".join(lines)
