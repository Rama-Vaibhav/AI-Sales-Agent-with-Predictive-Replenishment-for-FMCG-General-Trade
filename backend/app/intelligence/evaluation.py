"""Evaluation of the replenishment rules (docs/03 §3.6). Pure functions; nothing here invents accuracy.

* Quantity backtest (one step): predict the workbook Last quantity using only the earlier Previous
  quantity, against a naive global-mean baseline built from pre-period data only.
* Timing backtest (rolling origin, no look-ahead): for pairs with >= 3 dated order occasions,
  predict occasion k from occasions < k. The workbook has one dated order per pair, so this
  reports 0 eligible pairs rather than a number it cannot support.
* Diagnostics: distributions that make the data's limits visible.
* Outcome checks: a confirmed prototype order compared with the prediction current at that moment.
  These are labelled separately: an order triggered by our own call is not an organic reorder.
"""
from __future__ import annotations

import statistics
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta

from app.config import IntelligenceConfig
from app.intelligence.replenishment import estimate_interval, merge_same_day


def _mae(errors: list[float]) -> float | None:
    return round(statistics.fmean(abs(e) for e in errors), 3) if errors else None


def _mape(pred: list[float], actual: list[float]) -> float | None:
    pairs = [(p, a) for p, a in zip(pred, actual) if a]
    return round(100 * statistics.fmean(abs(p - a) / a for p, a in pairs), 1) if pairs else None


@dataclass(frozen=True)
class QtyRow:
    prev_qty: int
    last_qty: int
    avg_monthly_qty: int


def quantity_backtest(rows: list[QtyRow]) -> dict:
    if not rows:
        return {"n": 0, "note": "no rows"}
    actual = [r.last_qty for r in rows]
    prev = [r.prev_qty for r in rows]
    baseline_value = statistics.fmean(prev)  # pre-period information only
    avg = [r.avg_monthly_qty for r in rows]
    return {
        "n": len(rows),
        "target": "workbook Last_Order_Quantity_Units",
        "engine_rule_previous_qty": {
            "description": "Engine quantity rule restricted to data before the target order (= previous quantity)",
            "mae_units": _mae([p - a for p, a in zip(prev, actual)]),
            "mape_pct": _mape(prev, actual),
        },
        "baseline_global_mean": {
            "description": "Naive baseline: mean of all Previous quantities",
            "value": round(baseline_value, 3),
            "mae_units": _mae([baseline_value - a for a in actual]),
            "mape_pct": _mape([baseline_value] * len(actual), actual),
        },
        "average_monthly_qty_as_predictor": {
            "description": "Average_Monthly_Quantity_Units as the predictor",
            "mae_units": _mae([p - a for p, a in zip(avg, actual)]),
            "mape_pct": _mape(avg, actual),
            "caveat": "The averaging window is undocumented (DQ08) and may include the target order: possible leakage.",
        },
    }


def timing_backtest(pairs: dict[tuple[str, str], list[tuple[date, int]]], avg_monthly: dict[tuple[str, str], int],
                    retailer_frequency: dict[str, int], cfg: IntelligenceConfig, min_occasions: int = 3) -> dict:
    """Rolling-origin backtest. Each prediction uses only occasions strictly before the target."""
    errors: list[int] = []
    per_pair: list[dict] = []
    eligible = 0
    for (rid, sku), evs in sorted(pairs.items()):
        occ = merge_same_day(evs)
        if len(occ) < min_occasions:
            continue
        eligible += 1
        for k in range(1, len(occ)):
            est = estimate_interval(occ[:k], avg_monthly.get((rid, sku)), retailer_frequency.get(rid), cfg)
            if est.interval_days is None:
                continue
            predicted = occ[k - 1][0] + timedelta(days=est.interval_days)
            err = (predicted - occ[k][0]).days
            errors.append(err)
            per_pair.append({"retailer_id": rid, "sku_id": sku, "k": k, "method": est.method.value,
                             "predicted": predicted.isoformat(), "actual": occ[k][0].isoformat(), "error_days": err})
    total_pairs = len(pairs)
    result = {
        "pairs_considered": total_pairs,
        "eligible_pairs": eligible,
        "min_dated_occasions": min_occasions,
        "predictions": len(errors),
        "mae_days": _mae(errors),
        "median_abs_error_days": statistics.median(abs(e) for e in errors) if errors else None,
        "within_3_days_pct": round(100 * sum(abs(e) <= 3 for e in errors) / len(errors), 1) if errors else None,
        "details": per_pair[:500],
    }
    if eligible == 0:
        result["note"] = ("No pair has enough dated orders to backtest reorder timing. The workbook holds one dated "
                          "order per retailer x SKU, so timing accuracy cannot be measured. This is not an accuracy "
                          "claim; the harness is ready for real transaction history.")
    return result


def diagnostics(rows: list[dict]) -> dict:
    """rows: current predictions as dicts with interval_days, days_since_last_order, retailer_frequency_days,
    replenishment_status, timing_status, confidence_level, interval_method, is_lapsed."""
    if not rows:
        return {"pairs": 0}
    intervals = [r["interval_days"] for r in rows if r["interval_days"]]
    ratios = [r["days_since_last_order"] / r["interval_days"] for r in rows
              if r["interval_days"] and r["days_since_last_order"] is not None]
    over_freq = [r for r in rows if r.get("retailer_frequency_days") and r["days_since_last_order"] is not None
                 and r["days_since_last_order"] > r["retailer_frequency_days"]]
    buckets = Counter("<=1.0" if x <= 1 else "1.0-1.5" if x <= 1.5 else "1.5-2.5" if x <= 2.5 else ">2.5"
                      for x in ratios)
    return {
        "pairs": len(rows),
        "interval_days": {"min": min(intervals), "median": statistics.median(intervals), "max": max(intervals)}
        if intervals else None,
        "days_since_over_interval": {k: buckets.get(k, 0) for k in ("<=1.0", "1.0-1.5", "1.5-2.5", ">2.5")},
        "pairs_older_than_retailer_frequency_pct": round(100 * len(over_freq) / len(rows), 1),
        "method": dict(Counter(r["interval_method"] for r in rows)),
        "replenishment_status": dict(Counter(r["replenishment_status"] for r in rows)),
        "confidence": dict(Counter(r["confidence_level"] for r in rows)),
        "lapsed": sum(bool(r["is_lapsed"]) for r in rows),
        "interpretation": ("Retailer Purchase_Frequency_Days measures how often the retailer orders anything; "
                           "using it as a per-SKU interval would mark this share of pairs late on day one."),
    }


def outcome_check(predicted_date: date | None, predicted_qty: int | None, actual_date: date,
                  actual_qty: int) -> dict:
    return {
        "error_days": (actual_date - predicted_date).days if predicted_date else None,
        "qty_error": (actual_qty - predicted_qty) if predicted_qty is not None else None,
        "label": "PROTOTYPE_OUTCOME_CHECK",
        "caveat": "Order prompted by our own call; not an organic reorder and not an accuracy measure.",
    }
