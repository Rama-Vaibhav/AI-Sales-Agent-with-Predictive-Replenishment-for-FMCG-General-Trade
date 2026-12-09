"""Predictive replenishment engine: pure functions over plain records (no database access).

Methodology: docs/03_intelligence_methodology.md §3.2–3.5. Every threshold comes from
`config/intelligence.yaml`; nothing here is hard-coded per retailer or SKU.

Predictions are hypotheses about when a retailer may need a product. They say nothing about the
retailer's actual shelf stock, and the confidence score is an evidence score, not a probability.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from math import floor
from typing import Any

from app.config import IntelligenceConfig
from app.domain.enums import ConfidenceLevel, IntervalMethod, ReplenishmentStatus, TimingStatus


# --------------------------------------------------------------------------- helpers
def round_half_up(x: Fraction | float | int) -> int:
    """Deterministic half-up rounding (22.5 -> 23), unlike Python's banker's rounding."""
    return floor(Fraction(x) + Fraction(1, 2))


def fmt_date(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


def _frac(value: Any) -> Fraction:
    return Fraction(str(value))


def _tiered(value: float, tiers: list[dict], key: str) -> int:
    for tier in tiers:
        limit = tier.get(key)
        if limit is None or value <= limit:
            return int(tier["points"])
    return int(tiers[-1]["points"])


# --------------------------------------------------------------------------- inputs / outputs
@dataclass(frozen=True)
class PairInput:
    """Everything the engine needs for one retailer x SKU pair."""

    retailer_id: str
    sku_id: str
    distributor_id: str
    product_label: str  # e.g. "Parachute Coconut Oil 500 ml"
    selling_unit: str  # e.g. "piece", "5-litre pack"
    moq_units: int
    billing_price: Decimal
    events: tuple[tuple[date, int], ...]  # dated purchases (workbook last order + confirmed orders)
    prev_qty_undated: int | None  # workbook Previous_Order_Quantity: earlier than the dated order, no date
    avg_monthly_qty: int | None  # workbook Average_Monthly_Quantity
    retailer_frequency_days: int | None  # Retailer_Preferences.Purchase_Frequency_Days
    atp_units: int | None  # mapped distributor only; None = no stock record
    stock_status: str | None
    inventory_fresh: bool
    inventory_snapshot_date: date | None = None
    inventory_age_days: int | None = None


@dataclass
class PredictionResult:
    retailer_id: str
    sku_id: str
    distributor_id: str
    last_order_date: date | None
    last_order_qty: int | None
    interval_days: int | None
    interval_method: IntervalMethod
    n_observed_intervals: int
    expected_reorder_date: date | None
    days_since_last_order: int | None
    days_until_due: int | None
    is_lapsed: bool
    suggested_qty: int | None
    fulfillable_qty: int | None
    qty_basis: dict
    confidence_score: int
    confidence_level: ConfidenceLevel
    timing_status: TimingStatus
    replenishment_status: ReplenishmentStatus
    atp_units: int | None
    stock_status: str | None
    inventory_fresh: bool
    opportunity_value: Decimal | None
    fulfillable_value: Decimal | None
    explanation: str
    factors: dict = field(default_factory=dict)

    @property
    def is_opportunity_status(self) -> bool:
        return self.timing_status in (TimingStatus.APPROACHING_REORDER, TimingStatus.DUE_FOR_REORDER,
                                      TimingStatus.OVERDUE)


# --------------------------------------------------------------------------- interval
@dataclass(frozen=True)
class IntervalEstimate:
    method: IntervalMethod
    interval: Fraction | None  # unrounded estimate
    interval_days: int | None  # half-up rounded
    prior: Fraction | None
    prior_source: str | None  # CONSUMPTION | RETAILER_FREQUENCY
    prior_clamped: bool
    observed: tuple[int, ...]
    cv: float | None


def merge_same_day(events: tuple[tuple[date, int], ...] | list[tuple[date, int]]) -> list[tuple[date, int]]:
    """Purchases on the same date are one order occasion (quantities summed), sorted by date."""
    merged: dict[date, int] = {}
    for d, q in events:
        merged[d] = merged.get(d, 0) + int(q)
    return sorted(merged.items())


def consumption_prior(last_qty: int | None, avg_monthly: int | None, cfg: IntelligenceConfig
                      ) -> tuple[Fraction | None, bool]:
    """Days the last order lasts at the average monthly rate, clamped to [min, max]."""
    if not last_qty or last_qty <= 0 or not avg_monthly or avg_monthly <= 0:
        return None, False
    raw = Fraction(last_qty * 30, avg_monthly)
    lo, hi = _frac(cfg.require("interval.min_days")), _frac(cfg.require("interval.max_days"))
    clamped = min(max(raw, lo), hi)
    return clamped, clamped != raw


def estimate_interval(occasions: list[tuple[date, int]], avg_monthly: int | None, retailer_frequency: int | None,
                      cfg: IntelligenceConfig) -> IntervalEstimate:
    if not occasions:
        return IntervalEstimate(IntervalMethod.INSUFFICIENT_DATA, None, None, None, None, False, (), None)
    observed = tuple((b[0] - a[0]).days for a, b in zip(occasions, occasions[1:]))
    n = len(observed)
    prior, clamped = consumption_prior(occasions[-1][1], avg_monthly, cfg)
    prior_source = "CONSUMPTION" if prior is not None else None
    if prior is None and retailer_frequency and retailer_frequency > 0:
        prior, prior_source = Fraction(retailer_frequency), "RETAILER_FREQUENCY"
    cv = None
    if n >= 2:
        mean = statistics.fmean(observed)
        cv = statistics.pstdev(observed) / mean if mean > 0 else None
    if n >= 1:
        k = _frac(cfg.require("interval.prior_weight_k"))
        med = Fraction(statistics.median(observed)).limit_denominator(2)
        interval = (n * med + k * prior) / (n + k) if prior is not None else med
        return IntervalEstimate(IntervalMethod.OBSERVED_BLENDED, interval, round_half_up(interval), prior,
                                prior_source, clamped, observed, cv)
    if prior_source == "CONSUMPTION":
        return IntervalEstimate(IntervalMethod.CONSUMPTION_IMPLIED, prior, round_half_up(prior), prior,
                                prior_source, clamped, observed, cv)
    if prior_source == "RETAILER_FREQUENCY":
        return IntervalEstimate(IntervalMethod.RETAILER_FREQUENCY, prior, round_half_up(prior), prior,
                                prior_source, False, observed, cv)
    return IntervalEstimate(IntervalMethod.INSUFFICIENT_DATA, None, None, None, None, False, observed, cv)


def timing_status(days_until_due: int, cfg: IntelligenceConfig) -> TimingStatus:
    approaching = int(cfg.require("status.approaching_days"))
    grace = int(cfg.require("status.due_grace_days"))
    if days_until_due > approaching:
        return TimingStatus.NOT_DUE
    if days_until_due >= 1:
        return TimingStatus.APPROACHING_REORDER
    if days_until_due >= -grace:
        return TimingStatus.DUE_FOR_REORDER
    return TimingStatus.OVERDUE


# --------------------------------------------------------------------------- quantity
def suggest_quantity(quantities: list[int], avg_monthly: int | None, moq: int, atp: int | None,
                     cfg: IntelligenceConfig) -> dict:
    """Typical recent order size, bounded by observed sizes, rounded up to MOQ, capped by ATP."""
    window = int(cfg.require("quantity.recent_orders"))
    recent = [q for q in quantities if q and q > 0][-window:]
    if not recent:
        return {"suggested": None, "fulfillable": None, "recent": [], "flags": ["no order quantities"]}
    typical_exact = Fraction(statistics.median(recent)).limit_denominator(2)
    q = round_half_up(typical_exact)
    lo, hi = min(recent), max(recent)
    q = min(max(q, lo), hi)
    flags: list[str] = []
    implausible = bool(avg_monthly and avg_monthly > 0
                       and q > float(cfg.require("quantity.implausible_multiple")) * avg_monthly)
    if implausible:
        flags.append("typical order exceeds 2x the average monthly quantity")
    moq = max(int(moq or 1), 1)
    q_moq = -(-q // moq) * moq
    if q_moq != q:
        flags.append(f"rounded up to MOQ multiple of {moq}")
    available = max(int(atp or 0), 0)
    fulfillable = (min(q_moq, available) // moq) * moq
    return {"suggested": q_moq, "fulfillable": fulfillable, "recent": recent,
            "typical_exact": float(typical_exact), "bounds": [lo, hi], "moq": moq,
            "implausible": implausible, "flags": flags}


# --------------------------------------------------------------------------- confidence
def confidence(est: IntervalEstimate, recent_qty: list[int], recency_ratio: float | None, complete: bool,
               implausible: bool, cfg: IntelligenceConfig) -> tuple[int, ConfidenceLevel, dict]:
    ev = cfg.require("confidence.evidence")
    n = len(est.observed)
    if est.method == IntervalMethod.OBSERVED_BLENDED:
        if n >= 3 and est.cv is not None and est.cv <= float(cfg.require("confidence.cv_max_for_top")):
            evidence, evidence_note = int(ev["observed_3plus_low_cv"]), f"{n} observed repeat-order intervals, regular"
        elif n >= 2:
            irregular = n >= 3
            evidence = int(ev["observed_2plus"])
            evidence_note = f"{n} observed repeat-order intervals" + (", irregular" if irregular else "")
        else:
            evidence, evidence_note = int(ev["observed_1"]), "1 observed repeat-order interval"
    elif est.method == IntervalMethod.CONSUMPTION_IMPLIED:
        evidence, evidence_note = int(ev["consumption_implied"]), "timing is consumption-based with no repeat-order history"
    elif est.method == IntervalMethod.RETAILER_FREQUENCY:
        evidence, evidence_note = int(ev["retailer_frequency"]), "no per-SKU rate; retailer-level frequency used"
    else:
        evidence, evidence_note = 0, "insufficient data"

    tiers_q = cfg.require("confidence.qty_consistency")
    if len(recent_qty) >= 2:
        mean = statistics.fmean(recent_qty)
        rel = (max(recent_qty) - min(recent_qty)) / mean if mean > 0 else 1.0
        consistency = _tiered(rel, tiers_q, "max_rel_diff")
        sizes = " and ".join(str(q) for q in recent_qty) if len(recent_qty) == 2 else ", ".join(map(str, recent_qty))
        consistency_note = (f"consistent order sizes of {sizes}" if consistency >= int(tiers_q[0]["points"])
                            else f"order sizes vary ({' vs '.join(map(str, recent_qty))})")
    else:
        rel = None
        consistency = int(tiers_q[-1]["points"])
        consistency_note = "only one order size observed"

    tiers_r = cfg.require("confidence.recency")
    if recency_ratio is None:
        recency, recency_note = int(tiers_r[-1]["points"]), None
    else:
        recency = _tiered(max(recency_ratio, 0.0), tiers_r, "max_ratio")
        recency_note = None if recency == int(tiers_r[0]["points"]) else (
            "long gap since the last order" if recency > int(tiers_r[-1]["points"])
            else "the gap since the last order is far beyond the usual interval")

    comp = cfg.require("confidence.completeness")
    completeness = int(comp["full"] if complete else comp["partial"])
    penalty = int(cfg.require("quantity.implausible_penalty")) if implausible else 0
    score = max(0, min(100, evidence + consistency + recency + completeness - penalty))

    t = cfg.require("confidence.tiers")
    if est.method in (IntervalMethod.RETAILER_FREQUENCY, IntervalMethod.INSUFFICIENT_DATA):
        level = ConfidenceLevel.LOW
    elif (score >= int(t["high_min"]) and n >= int(t["high_requires_observed_intervals"])
          and est.cv is not None and est.cv <= float(cfg.require("confidence.cv_max_for_top"))):
        level = ConfidenceLevel.HIGH  # needs repeat-order evidence AND regular intervals
    elif score >= int(t["medium_min"]):
        level = ConfidenceLevel.MEDIUM
    else:
        level = ConfidenceLevel.LOW
    notes = [evidence_note, consistency_note] + ([recency_note] if recency_note else []) + (
        ["typical order size is implausibly large vs monthly volume"] if implausible else [])
    if score >= int(t["high_min"]) and level != ConfidenceLevel.HIGH and est.method != IntervalMethod.INSUFFICIENT_DATA:
        notes.append(f"HIGH needs >= {t['high_requires_observed_intervals']} regular observed repeat-order intervals")
    points = {"evidence": evidence, "consistency": consistency, "recency": recency, "completeness": completeness,
              "implausible_penalty": -penalty, "total": score, "qty_relative_range": rel,
              "recency_ratio": recency_ratio, "notes": notes}
    return score, level, points


# --------------------------------------------------------------------------- main entry
def predict_pair(p: PairInput, business_date: date, cfg: IntelligenceConfig) -> PredictionResult:
    occasions = merge_same_day(p.events)
    est = estimate_interval(occasions, p.avg_monthly_qty, p.retailer_frequency_days, cfg)
    quantities = ([p.prev_qty_undated] if p.prev_qty_undated else []) + [q for _, q in occasions]
    qty = suggest_quantity(quantities, p.avg_monthly_qty, p.moq_units, p.atp_units, cfg)

    last_date, last_qty = (occasions[-1] if occasions else (None, None))
    days_since = (business_date - last_date).days if last_date else None
    expected = days_until = None
    lapsed = False
    recency_ratio = None
    if est.interval_days is not None and last_date is not None:
        expected = last_date + timedelta(days=est.interval_days)
        days_until = (expected - business_date).days
        # Recency and lapse use the published (whole-day) interval so anyone can verify them from the output.
        recency_ratio = days_since / est.interval_days if est.interval_days else None
        lapsed = days_since > float(cfg.require("interval.lapse_multiple")) * est.interval_days
        t_status = timing_status(days_until, cfg)
    else:
        t_status = TimingStatus.INSUFFICIENT_DATA

    complete = bool(last_date and p.prev_qty_undated and last_qty and p.avg_monthly_qty and p.avg_monthly_qty > 0)
    score, level, points = confidence(est, qty["recent"], recency_ratio, complete, qty.get("implausible", False), cfg)

    r_status = ReplenishmentStatus(t_status.value)
    suggested, fulfillable = qty["suggested"], qty["fulfillable"]
    constrained = (t_status in (TimingStatus.APPROACHING_REORDER, TimingStatus.DUE_FOR_REORDER, TimingStatus.OVERDUE)
                   and suggested is not None and (p.atp_units or 0) < suggested)
    if constrained:
        r_status = ReplenishmentStatus.INVENTORY_CONSTRAINED
    opp_value = (p.billing_price * suggested).quantize(Decimal("0.01")) if suggested is not None else None
    ful_value = (p.billing_price * fulfillable).quantize(Decimal("0.01")) if fulfillable is not None else None

    result = PredictionResult(
        retailer_id=p.retailer_id, sku_id=p.sku_id, distributor_id=p.distributor_id,
        last_order_date=last_date, last_order_qty=last_qty, interval_days=est.interval_days,
        interval_method=est.method, n_observed_intervals=len(est.observed), expected_reorder_date=expected,
        days_since_last_order=days_since, days_until_due=days_until, is_lapsed=lapsed,
        suggested_qty=suggested, fulfillable_qty=fulfillable, qty_basis=qty, confidence_score=score,
        confidence_level=level, timing_status=t_status, replenishment_status=r_status, atp_units=p.atp_units,
        stock_status=p.stock_status, inventory_fresh=p.inventory_fresh, opportunity_value=opp_value,
        fulfillable_value=ful_value, explanation="",
        factors={
            "interval": {"method": est.method.value, "exact_days": float(est.interval) if est.interval else None,
                         "prior_days": float(est.prior) if est.prior else None, "prior_source": est.prior_source,
                         "prior_clamped": est.prior_clamped, "observed_intervals": list(est.observed),
                         "cv": est.cv, "prior_weight_k": cfg.require("interval.prior_weight_k")},
            "rate_units_per_day": (p.avg_monthly_qty / 30) if p.avg_monthly_qty else None,
            "avg_monthly_qty": p.avg_monthly_qty, "prev_qty_undated": p.prev_qty_undated,
            "retailer_frequency_days": p.retailer_frequency_days,
            "expected_sell_through_units": (round(p.avg_monthly_qty / 30 * float(est.interval), 1)
                                            if p.avg_monthly_qty and est.interval else None),
            "confidence": points, "constrained": constrained,
            "inventory": {"atp_units": p.atp_units, "stock_status": p.stock_status, "fresh": p.inventory_fresh,
                          "snapshot_date": p.inventory_snapshot_date.isoformat() if p.inventory_snapshot_date else None,
                          "age_days": p.inventory_age_days},
        },
    )
    result.explanation = explain(p, result, est, cfg)
    return result


def explain(p: PairInput, r: PredictionResult, est: IntervalEstimate, cfg: IntelligenceConfig) -> str:
    """Template explanation built only from computed values (no LLM)."""
    if r.interval_method == IntervalMethod.INSUFFICIENT_DATA:
        return (f"{p.retailer_id} has no dated purchase or usable rate for {p.product_label}, so no reorder date "
                "is predicted. INSUFFICIENT DATA.")
    parts: list[str] = []
    prev = f", previously {p.prev_qty_undated}" if p.prev_qty_undated else ""
    parts.append(f"{p.retailer_id} last ordered {p.product_label} on {fmt_date(r.last_order_date)} "
                 f"({r.last_order_qty} unit{'s' if r.last_order_qty != 1 else ''}{prev}).")
    exp = fmt_date(r.expected_reorder_date)
    if r.interval_method == IntervalMethod.CONSUMPTION_IMPLIED:
        clamp = " (clamped to the plausible range)" if est.prior_clamped else ""
        parts.append(f"At its average of {p.avg_monthly_qty} units/month, that order covers about "
                     f"{r.interval_days} days{clamp}, so a reorder was expected around {exp}.")
    elif r.interval_method == IntervalMethod.OBSERVED_BLENDED:
        gaps = ", ".join(str(g) for g in est.observed)
        prior_txt = (f"the consumption estimate of {round_half_up(est.prior)} days" if est.prior_source == "CONSUMPTION"
                     else f"the retailer's ordering frequency of {round_half_up(est.prior)} days" if est.prior
                     else "no prior")
        parts.append(f"Observed reorder gap(s) of {gaps} days, blended with {prior_txt}, give an interval of about "
                     f"{r.interval_days} days, so the next reorder is expected around {exp}.")
    else:
        parts.append(f"No per-SKU consumption rate is available, so the retailer's overall ordering frequency "
                     f"({p.retailer_frequency_days} days) is used as a fallback: a reorder was expected around {exp}.")
    d = r.days_until_due
    if d < 0:
        parts.append(f"It is {-d} day{'s' if d != -1 else ''} past that.")
    elif d == 0:
        parts.append("It is due today.")
    else:
        parts.append(f"That is {d} day{'s' if d != 1 else ''} from now.")
    if r.is_lapsed:
        parts.append(f"It has been {r.days_since_last_order} days since the last order, more than "
                     f"{cfg.require('interval.lapse_multiple')}x the usual interval: the retailer may have delisted or switched.")
    snap = f"snapshot {fmt_date(p.inventory_snapshot_date)}" if p.inventory_snapshot_date else "no stock record"
    stale = "" if p.inventory_fresh else " The stock update is not current and will be confirmed before dispatch."
    atp = p.atp_units or 0
    if r.suggested_qty is not None:
        if atp == 0:
            parts.append(f"Distributor {p.distributor_id} shows 0 units ({snap}), so this cannot be fulfilled now.{stale}")
        elif atp < r.suggested_qty:
            parts.append(f"Distributor {p.distributor_id} shows only {atp} units ({snap}) against a suggested "
                         f"{r.suggested_qty}, so it can be only partly fulfilled.{stale}")
        else:
            parts.append(f"Distributor {p.distributor_id} can fulfil it (ATP {atp}, {snap}).{stale}")
        recent = r.qty_basis.get("recent", [])
        basis = (f"the median of recent orders ({', '.join(map(str, recent))})" if len(recent) > 1
                 else "the last order size")
        parts.append(f"Suggested {r.suggested_qty} units, based on {basis}; ask about current stock first.")
    notes = r.factors["confidence"]["notes"]
    parts.append(f"{r.confidence_level.value} confidence ({r.confidence_score}/100 evidence score): "
                 f"{', '.join(n for n in notes if n)}.")
    return " ".join(parts)
