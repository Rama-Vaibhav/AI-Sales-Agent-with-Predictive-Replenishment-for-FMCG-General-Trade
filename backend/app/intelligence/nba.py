"""Next Best Action engine (docs/03 §3.7). Pure functions over plain records.

Step 1  hard gates G1-G6, evaluated in order; every gate result is kept for audit and the first gate
        that fails decides the action. Gates are code, never prompts, and the score cannot override them.
Step 2  transparent priority score (configurable weights) for retailers that pass the gates.
Step 3  G7 calling window decides CALL_NOW vs SCHEDULE_CALL; objectives and a template explanation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from fractions import Fraction

from app.config import IntelligenceConfig
from app.domain.enums import CallOutcome, ConfidenceLevel, NbaAction, NbaObjective, OpportunityKind, TimingStatus
from app.intelligence.assortment import AssortmentCandidate
from app.intelligence.replenishment import fmt_date, round_half_up

UNSUCCESSFUL = {CallOutcome.NO_ANSWER.value, CallOutcome.BUSY.value, CallOutcome.FAILED.value}
NOT_CONNECTED = UNSUCCESSFUL | {None}
CONF_FACTOR = {ConfidenceLevel.HIGH: 1.0, ConfidenceLevel.MEDIUM: 0.65, ConfidenceLevel.LOW: 0.3}
ZERO = Decimal("0.00")


# --------------------------------------------------------------------------- inputs
@dataclass(frozen=True)
class OpportunityIn:
    prediction_id: int | None
    sku_id: str
    product_label: str
    timing_status: TimingStatus
    days_until_due: int | None
    expected_reorder_date: date | None
    is_lapsed: bool
    suggested_qty: int | None
    atp_units: int  # live ATP at the mapped distributor
    inventory_fresh: bool
    moq: int
    billing_price: Decimal
    confidence_level: ConfidenceLevel
    last_order_date: date | None = None
    last_order_qty: int | None = None


@dataclass(frozen=True)
class CallRecord:
    at: datetime  # business-clock time the call started
    outcome: str | None


@dataclass
class RetailerNbaInput:
    retailer_id: str
    name: str
    city: str
    segment: str
    distributor_id: str
    window_start: time
    window_end: time
    window_text: str
    dnc: bool = False
    dnc_source: str | None = None
    open_complaints: list[dict] = field(default_factory=list)  # {id, category, created}
    blocking_escalations: list[dict] = field(default_factory=list)  # {id, reason, created}
    pending_callbacks: list[dict] = field(default_factory=list)  # {id, scheduled_for, requested_text}
    calls: list[CallRecord] = field(default_factory=list)
    predictions: list[OpportunityIn] = field(default_factory=list)
    cross_sell: AssortmentCandidate | None = None


@dataclass
class NbaDecision:
    retailer_id: str
    action: NbaAction
    objectives: list[str]
    priority_score: int | None
    priority_tier: str | None
    recommended_contact_at: datetime | None
    contact_window: str
    eligibility: dict
    score_breakdown: dict
    supporting_prediction_ids: list[int]
    exclusion_reasons: list[dict]
    explanation: str
    expires_at: datetime
    queue_section: str
    fulfillable_value: Decimal = ZERO
    opportunity_value: Decimal = ZERO
    cross_sell: dict | None = None


# --------------------------------------------------------------------------- time helpers
def _at(d: date, t: time, tz) -> datetime:
    return datetime.combine(d, t, tzinfo=tz)


def window_open(now: datetime, start: time, end: time) -> bool:
    return start <= now.timetz().replace(tzinfo=None) < end


def next_window_start(at: datetime, start: time, end: time) -> datetime:
    """The first moment >= `at` inside the calling window."""
    t = at.timetz().replace(tzinfo=None)
    if start <= t < end:
        return at
    if t < start:
        return _at(at.date(), start, at.tzinfo)
    return _at(at.date() + timedelta(days=1), start, at.tzinfo)


def end_of_day(now: datetime) -> datetime:
    return _at(now.date() + timedelta(days=1), time(0, 0), now.tzinfo)


def _fmt_dt(dt: datetime, now: datetime) -> str:
    return dt.strftime("%H:%M") + ("" if dt.date() == now.date() else f" on {fmt_date(dt.date())}")


# --------------------------------------------------------------------------- opportunity split (G6)
@dataclass
class OpportunitySplit:
    fulfillable: list[tuple[OpportunityIn, int]]  # (opportunity, fulfillable qty)
    constrained: list[tuple[OpportunityIn, int]]
    later: list[OpportunityIn]  # approaching but beyond the lead time
    not_due: list[OpportunityIn]


def split_opportunities(preds: list[OpportunityIn], cfg: IntelligenceConfig) -> OpportunitySplit:
    lead = int(cfg.require("nba.approaching_lead_days"))
    out = OpportunitySplit([], [], [], [])
    for p in preds:
        if p.suggested_qty is None or p.days_until_due is None:
            continue
        in_horizon = p.timing_status in (TimingStatus.DUE_FOR_REORDER, TimingStatus.OVERDUE) or (
            p.timing_status == TimingStatus.APPROACHING_REORDER and p.days_until_due <= lead)
        if in_horizon:
            moq = max(p.moq, 1)
            fq = (min(p.suggested_qty, max(p.atp_units, 0)) // moq) * moq
            (out.fulfillable if fq >= moq else out.constrained).append((p, fq))
        elif p.timing_status == TimingStatus.APPROACHING_REORDER:
            out.later.append(p)
        else:
            out.not_due.append(p)
    return out


def urgency_of(p: OpportunityIn) -> float:
    if p.timing_status == TimingStatus.OVERDUE:
        return 0.6 if p.is_lapsed else 1.0
    if p.timing_status == TimingStatus.DUE_FOR_REORDER:
        return 0.85
    return 0.5


# --------------------------------------------------------------------------- contact policy (G5)
@dataclass
class ContactCheck:
    blocked: bool
    attempt_limit: bool
    defer_until: datetime | None
    reasons: list[str]
    unsuccessful_7d: int


def contact_policy(calls: list[CallRecord], now: datetime, cfg: IntelligenceConfig) -> ContactCheck:
    c = cfg.require("nba.contact")
    past = [x for x in calls if x.at <= now]
    week = [x for x in past if x.at > now - timedelta(days=7)]
    unsuccessful = sorted(x.at for x in week if x.outcome in UNSUCCESSFUL)
    reasons: list[str] = []
    if len(unsuccessful) >= int(c["max_attempts_7d"]):
        return ContactCheck(True, True, unsuccessful[0] + timedelta(days=7),
                            [f"{len(unsuccessful)} unsuccessful attempts in 7 days (limit {c['max_attempts_7d']})"],
                            len(unsuccessful))
    defer: list[datetime] = []
    connected = [x.at for x in past if x.outcome not in NOT_CONNECTED]
    if connected and max(connected) > now - timedelta(hours=float(c["min_hours_between_connected"])):
        defer.append(max(connected) + timedelta(hours=float(c["min_hours_between_connected"])))
        reasons.append(f"connected call within the last {c['min_hours_between_connected']} h")
    declined = [x.at for x in past if x.outcome == CallOutcome.DECLINED.value]
    if declined and max(declined) > now - timedelta(days=float(c["decline_cooldown_days"])):
        defer.append(max(declined) + timedelta(days=float(c["decline_cooldown_days"])))
        reasons.append(f"retailer declined within the last {c['decline_cooldown_days']} days")
    if past and max(x.at for x in past) > now - timedelta(hours=float(c["retry_gap_hours"])):
        defer.append(max(x.at for x in past) + timedelta(hours=float(c["retry_gap_hours"])))
        reasons.append(f"last attempt less than {c['retry_gap_hours']} h ago")
    return ContactCheck(bool(defer), False, max(defer) if defer else None, reasons, len(unsuccessful))


# --------------------------------------------------------------------------- scoring
def raw_factors(split: OpportunitySplit, segment: str, unsuccessful_7d: int, cfg: IntelligenceConfig) -> dict:
    ful_value = sum((p.billing_price * q for p, q in split.fulfillable), ZERO)
    total_value = ful_value + sum((p.billing_price * p.suggested_qty for p, _ in split.constrained), ZERO) + sum(
        (p.billing_price * (p.suggested_qty - q) for p, q in split.fulfillable), ZERO)
    urgency = max((urgency_of(p) for p, _ in split.fulfillable), default=0.0)
    conf = (sum(CONF_FACTOR[p.confidence_level] * float(p.billing_price * q) for p, q in split.fulfillable)
            / float(ful_value)) if ful_value else 0.0
    stale = any(not p.inventory_fresh for p, _ in split.fulfillable)
    fulfil = (float(ful_value / total_value) if total_value else 0.0) * (0.5 if stale else 1.0)
    seg_scores = cfg.require("nba.segment_scores")
    return {"urgency": urgency, "value_inr": ful_value, "total_value_inr": total_value, "confidence": conf,
            "fulfillability": fulfil, "stale_inventory": stale,
            "segment": float(seg_scores.get(segment, 0.5)), "unsuccessful_7d": unsuccessful_7d}


def percentile_ranks(values: dict[str, Decimal]) -> dict[str, float]:
    """Average-rank percentile in [0, 1] (ties share a rank). A single retailer gets 1.0."""
    n = len(values)
    if n == 0:
        return {}
    if n == 1:
        return {k: 1.0 for k in values}
    ordered = sorted(values.values())
    out = {}
    for k, v in values.items():
        less = sum(1 for x in ordered if x < v)
        equal = sum(1 for x in ordered if x == v)
        out[k] = (less + (equal - 1) / 2) / (n - 1)
    return out


def score(factors: dict, value_pct: float, cfg: IntelligenceConfig) -> tuple[int, dict]:
    w = cfg.require("nba.weights")
    parts = {
        "urgency": factors["urgency"], "value": value_pct, "confidence": factors["confidence"],
        "fulfillability": factors["fulfillability"], "segment": factors["segment"],
    }
    contributions = {k: round(100 * float(w[k]) * v, 2) for k, v in parts.items()}
    penalty = int(cfg.require("nba.attempt_penalty")) * factors["unsuccessful_7d"]
    total = round_half_up(Fraction(str(sum(contributions.values())))) - penalty
    breakdown = {k: {"value": round(parts[k], 4), "weight": float(w[k]), "points": contributions[k]} for k in parts}
    breakdown["attempt_penalty"] = {"attempts_7d": factors["unsuccessful_7d"], "points": -penalty}
    breakdown["total"] = total
    breakdown["value_inr"] = str(factors["value_inr"])
    breakdown["stale_inventory_halved_fulfillability"] = factors["stale_inventory"]
    return total, breakdown


def tier_of(total: int, cfg: IntelligenceConfig) -> str | None:
    t = cfg.require("nba.tiers")
    if total >= int(t["p1"]):
        return "P1"
    if total >= int(t["p2"]):
        return "P2"
    if total >= int(t["p3"]):
        return "P3"
    return None


# --------------------------------------------------------------------------- decision
def _opp_phrase(p: OpportunityIn) -> str:
    d = p.days_until_due
    when = (f"{-d} days overdue" if d < 0 else "due today" if d == 0 else f"due in {d} day{'s' if d != 1 else ''}")
    lapsed = ", possibly lapsed" if p.is_lapsed else ""
    return f"{p.product_label} ({when}{lapsed}, {p.confidence_level.value})"


def _summary_counts(split: OpportunitySplit) -> tuple[int, int, int]:
    allp = [p for p, _ in split.fulfillable + split.constrained]
    return (sum(p.timing_status == TimingStatus.OVERDUE for p in allp),
            sum(p.timing_status == TimingStatus.DUE_FOR_REORDER for p in allp),
            sum(p.timing_status == TimingStatus.APPROACHING_REORDER for p in allp))


def decide_all(inputs: list[RetailerNbaInput], now: datetime, cfg: IntelligenceConfig) -> dict[str, NbaDecision]:
    prelim = {}
    for inp in inputs:
        split = split_opportunities(inp.predictions, cfg)
        contact = contact_policy(inp.calls, now, cfg)
        prelim[inp.retailer_id] = (inp, split, contact)
    blocked_early = {rid for rid, (inp, split, contact) in prelim.items()
                     if inp.dnc or (inp.open_complaints and not cfg.require("nba.allow_sales_with_open_complaint"))
                     or inp.blocking_escalations or contact.attempt_limit or not split.fulfillable}
    values = {rid: raw_factors(split, inp.segment, contact.unsuccessful_7d, cfg)["value_inr"]
              for rid, (inp, split, contact) in prelim.items() if rid not in blocked_early}
    pct = percentile_ranks(values)
    return {rid: _decide(inp, split, contact, pct.get(rid), now, cfg) for rid, (inp, split, contact) in prelim.items()}


def _decide(inp: RetailerNbaInput, split: OpportunitySplit, contact: ContactCheck, value_pct: float | None,
            now: datetime, cfg: IntelligenceConfig) -> NbaDecision:
    tz = now.tzinfo
    eod = end_of_day(now)
    head = f"{inp.retailer_id} {inp.name}, {inp.city}."
    n_over, n_due, n_appr = _summary_counts(split)
    opp_ids = [p.prediction_id for p, _ in split.fulfillable if p.prediction_id is not None]
    ful_value = sum((p.billing_price * q for p, q in split.fulfillable), ZERO)
    opp_value = ful_value + sum((p.billing_price * p.suggested_qty for p, _ in split.constrained), ZERO)
    elig: dict = {}
    exclusions: list[dict] = []

    def done(action, explanation, *, section, objectives=(), score_=None, tier=None, contact_at=None,
             expires=None, breakdown=None, cross=None) -> NbaDecision:
        return NbaDecision(
            retailer_id=inp.retailer_id, action=action, objectives=list(objectives), priority_score=score_,
            priority_tier=tier, recommended_contact_at=contact_at, contact_window=inp.window_text,
            eligibility=elig, score_breakdown=breakdown or {}, supporting_prediction_ids=opp_ids,
            exclusion_reasons=exclusions, explanation=explanation, expires_at=expires or eod,
            queue_section=section, fulfillable_value=ful_value, opportunity_value=opp_value, cross_sell=cross)

    # ---- every gate is evaluated and recorded (audit), then the first failure decides
    elig["G1_dnc"] = {"passed": not inp.dnc, "detail": f"DNC set (source: {inp.dnc_source})" if inp.dnc else "not on DNC"}
    allow_c = bool(cfg.require("nba.allow_sales_with_open_complaint"))
    elig["G2_complaint"] = {"passed": not inp.open_complaints or allow_c,
                            "detail": f"{len(inp.open_complaints)} open complaint(s)" if inp.open_complaints else "none open"}
    elig["G3_escalation"] = {"passed": not inp.blocking_escalations,
                             "detail": f"{len(inp.blocking_escalations)} pending escalation(s)"
                             if inp.blocking_escalations else "none pending"}
    grace = timedelta(minutes=float(cfg.require("nba.contact.callback_grace_minutes")))
    cbs = sorted(inp.pending_callbacks, key=lambda c: c["scheduled_for"])
    cb = cbs[0] if cbs else None
    cb_due = bool(cb and cb["scheduled_for"] <= now)
    elig["G4_callback"] = {"applies": cb is not None, "due_now": cb_due,
                           "detail": (f"callback #{cb['id']} requested for {_fmt_dt(cb['scheduled_for'], now)}"
                                      if cb else "no pending callback")}
    elig["G5_contact_limits"] = {"passed": not contact.blocked, "detail": "; ".join(contact.reasons) or "within limits",
                                 "unsuccessful_attempts_7d": contact.unsuccessful_7d,
                                 "defer_until": contact.defer_until.isoformat() if contact.defer_until else None}
    elig["G6_opportunity"] = {"passed": bool(split.fulfillable), "fulfillable": len(split.fulfillable),
                              "constrained": len(split.constrained), "approaching_later": len(split.later)}
    elig["G7_window"] = {"window": inp.window_text, "open_now": window_open(now, inp.window_start, inp.window_end)}

    opp_txt = (f"{n_over} overdue, {n_due} due and {n_appr} approaching replenishment opportunit"
               f"{'y' if n_over + n_due + n_appr == 1 else 'ies'}")

    if inp.dnc:
        exclusions.append({"code": "DNC", "detail": elig["G1_dnc"]["detail"]})
        return done(NbaAction.SKIP_CALL, f"SKIP_CALL · {head} Do-Not-Call is set (source: {inp.dnc_source}). "
                    f"This overrides {opp_txt}.", section="skipped")
    if inp.open_complaints and not allow_c:
        c = inp.open_complaints[0]
        exclusions.append({"code": "OPEN_COMPLAINT", "detail": f"complaint #{c['id']} ({c['category']})"})
        return done(NbaAction.RESOLVE_COMPLAINT,
                    f"RESOLVE_COMPLAINT · {head} Complaint #{c['id']} ({c['category']}) is open. Resolve it first: "
                    f"sales calls are suppressed while it is open ({opp_txt} on hold).", section="service")
    if inp.blocking_escalations:
        e = inp.blocking_escalations[0]
        exclusions.append({"code": "PENDING_ESCALATION", "detail": f"escalation #{e['id']} ({e['reason']})"})
        return done(NbaAction.HUMAN_ESCALATION,
                    f"HUMAN_ESCALATION · {head} Escalation #{e['id']} ({e['reason']}) is pending: route to a human "
                    "sales representative. The AI agent does not call.", section="service")

    cross = None
    if inp.cross_sell is not None:
        c = inp.cross_sell
        cross = {"sku_id": c.sku_id, "kind": c.kind.value, "rationale": c.rationale, "trial_qty": c.trial_qty,
                 "trial_qty_basis": c.trial_qty_basis, "atp_units": c.atp_units, "stock_status": c.stock_status,
                 "talking_point": c.talking_point, "source_label": c.source_label}

    def objectives_for(base: list[str]) -> list[str]:
        obj = list(base)
        if split.fulfillable:
            obj.append(NbaObjective.RECOMMEND_REPLENISHMENT.value)
        if inp.cross_sell is not None:
            obj.append(NbaObjective.EXPLORE_ASSORTMENT_GAP.value if inp.cross_sell.kind == OpportunityKind.ASSORTMENT_GAP
                       else NbaObjective.SUGGEST_CROSS_SELL.value)
        return obj

    sc, tier, breakdown = None, None, {}
    if split.fulfillable and value_pct is not None:
        sc, breakdown = score(raw_factors(split, inp.segment, contact.unsuccessful_7d, cfg), value_pct, cfg)
        tier = tier_of(sc, cfg)
    top = sorted(split.fulfillable, key=lambda x: (-urgency_of(x[0]), x[0].days_until_due, x[0].sku_id))
    top_txt = "; ".join(_opp_phrase(p) for p, _ in top[:3])
    stock_txt = (f"Distributor {inp.distributor_id} can fulfil {len(split.fulfillable)} of "
                 f"{len(split.fulfillable) + len(split.constrained)} (fulfillable value ₹{ful_value:,.2f})"
                 + (f"; {len(split.constrained)} constrained by stock" if split.constrained else "") + ".")
    stale_txt = (" Stock data is not current: disclose it and confirm before dispatch."
                 if breakdown.get("stale_inventory_halved_fulfillability") else "")
    cross_txt = (f" One validated suggestion: {cross['talking_point']}" if cross else "")
    score_txt = f" Score {sc} ({tier or 'below P3'})." if sc is not None else ""

    # ---- G4: a retailer-requested callback outranks the preferred window and the cooldown
    if cb is not None:
        late = now - cb["scheduled_for"]
        if cb_due:
            late_txt = (f" It is {int(late.total_seconds() // 60)} minutes past the requested time."
                        if late > grace else "")
            return done(NbaAction.CALL_NOW,
                        f"CALL_NOW · callback · {head} The retailer asked to be called back "
                        f"('{cb.get('requested_text') or 'callback'}') at {_fmt_dt(cb['scheduled_for'], now)}.{late_txt}"
                        + (f" Opportunities: {top_txt}. {stock_txt}" if top else "") + cross_txt + score_txt,
                        section="callbacks", objectives=objectives_for([NbaObjective.HANDLE_CALLBACK.value]),
                        score_=sc, tier="CB", contact_at=now, expires=now + grace if late <= grace else eod,
                        breakdown=breakdown, cross=cross)
        return done(NbaAction.SCHEDULE_CALLBACK,
                    f"SCHEDULE_CALLBACK · {head} Callback requested for {_fmt_dt(cb['scheduled_for'], now)} "
                    f"('{cb.get('requested_text') or 'callback'}'). The retailer's request outranks the preferred "
                    f"window ({inp.window_text})." + (f" Opportunities: {top_txt}." if top else "") + score_txt,
                    section="callbacks", objectives=objectives_for([NbaObjective.HANDLE_CALLBACK.value]),
                    score_=sc, tier="CB", contact_at=cb["scheduled_for"], expires=cb["scheduled_for"],
                    breakdown=breakdown, cross=cross)

    # ---- G5 contact limits
    if contact.attempt_limit:
        exclusions.append({"code": "ATTEMPT_LIMIT", "detail": contact.reasons[0]})
        return done(NbaAction.NO_ACTION, f"NO_ACTION · {head} Attempt limit reached: {contact.reasons[0]}. "
                    f"Next review {fmt_date(contact.defer_until.date())}.", section="no_action",
                    contact_at=contact.defer_until, expires=min(eod, contact.defer_until))

    # ---- G6 real opportunity
    if not split.fulfillable:
        if split.constrained:
            items = "; ".join(f"{p.product_label} (needs {p.suggested_qty}, ATP {p.atp_units})"
                              for p, _ in split.constrained[:3])
            exclusions.append({"code": "INVENTORY_CONSTRAINED", "detail": items})
            return done(NbaAction.NO_ACTION, f"NO_ACTION · {head} {opp_txt.capitalize()}, but none can be fulfilled "
                        f"by {inp.distributor_id} now: {items}. Listed as inventory-constrained.", section="constrained")
        lead = int(cfg.require("nba.approaching_lead_days"))
        if split.later:
            first = min(split.later, key=lambda p: p.expected_reorder_date)
            when = next_window_start(max(_at(first.expected_reorder_date - timedelta(days=lead), inp.window_start, tz),
                                         now), inp.window_start, inp.window_end)
            exclusions.append({"code": "NOT_YET_DUE", "detail": f"earliest: {_opp_phrase(first)}"})
            return done(NbaAction.SCHEDULE_CALL, f"SCHEDULE_CALL · {head} Nothing is due yet; {_opp_phrase(first)}. "
                        f"Call {lead} days before it is due: {_fmt_dt(when, now)} ({inp.window_text}).",
                        section="scheduled", objectives=[NbaObjective.RECOMMEND_REPLENISHMENT.value],
                        contact_at=when, expires=min(eod, when))
        review = min((p.expected_reorder_date - timedelta(days=lead) for p in split.not_due
                      if p.expected_reorder_date), default=None)
        exclusions.append({"code": "NO_OPPORTUNITY", "detail": "no due or approaching product"})
        review_txt = f" Next review {fmt_date(review)}." if review else " No usable purchase history."
        return done(NbaAction.NO_ACTION, f"NO_ACTION · {head} No replenishment opportunity is due.{review_txt}",
                    section="no_action", contact_at=_at(review, inp.window_start, tz) if review else None)

    # ---- score threshold
    if tier is None:
        exclusions.append({"code": "SCORE_BELOW_THRESHOLD", "detail": f"score {sc} < {cfg.require('nba.tiers.p3')}"})
        return done(NbaAction.NO_ACTION, f"NO_ACTION · {head} Opportunity too weak today (score {sc}). "
                    f"{top_txt}. Next review {fmt_date(now.date() + timedelta(days=1))}.", section="no_action",
                    score_=sc, breakdown=breakdown)

    # ---- G5 deferral (cooldown / retry gap) keeps the opportunity but moves the time
    if contact.blocked:
        when = next_window_start(contact.defer_until, inp.window_start, inp.window_end)
        exclusions.append({"code": "CONTACT_COOLDOWN", "detail": "; ".join(contact.reasons)})
        return done(NbaAction.SCHEDULE_CALL, f"SCHEDULE_CALL · {tier} · {head} {top_txt}. {stock_txt} Deferred: "
                    f"{'; '.join(contact.reasons)}. Next contact {_fmt_dt(when, now)}.{stale_txt}{score_txt}",
                    section="scheduled", objectives=objectives_for([]), score_=sc, tier=tier, contact_at=when,
                    expires=min(eod, when), breakdown=breakdown, cross=cross)

    # ---- G7 calling window
    if window_open(now, inp.window_start, inp.window_end):
        return done(NbaAction.CALL_NOW, f"CALL_NOW · {tier} · {head} {top_txt}. {stock_txt} The calling window "
                    f"{inp.window_text} is open. Ask about current stock before suggesting quantities."
                    f"{stale_txt}{cross_txt}{score_txt}", section="call_now", objectives=objectives_for([]),
                    score_=sc, tier=tier, contact_at=now,
                    expires=_at(now.date(), inp.window_end, tz), breakdown=breakdown, cross=cross)
    when = next_window_start(now, inp.window_start, inp.window_end)
    return done(NbaAction.SCHEDULE_CALL, f"SCHEDULE_CALL · {tier} · {head} {top_txt}. {stock_txt} Outside the calling "
                f"window: scheduled for {_fmt_dt(when, now)} ({inp.window_text}).{stale_txt}{cross_txt}{score_txt}",
                section="scheduled", objectives=objectives_for([]), score_=sc, tier=tier, contact_at=when,
                expires=min(eod, when), breakdown=breakdown, cross=cross)


# --------------------------------------------------------------------------- dial-time eligibility
def dial_eligibility(inp: RetailerNbaInput, now: datetime, cfg: IntelligenceConfig) -> list[dict]:
    """Hard compliance checks re-run at the moment a call starts. Empty list = eligible."""
    reasons: list[dict] = []
    if inp.dnc:
        reasons.append({"code": "DNC", "message": f"Retailer is on Do-Not-Call (source: {inp.dnc_source})"})
    if inp.open_complaints and not cfg.require("nba.allow_sales_with_open_complaint"):
        reasons.append({"code": "OPEN_COMPLAINT", "message": "An open complaint must be resolved before sales calls"})
    if inp.blocking_escalations:
        reasons.append({"code": "PENDING_ESCALATION", "message": "A human escalation is pending; the AI does not call"})
    due_cb = any(c["scheduled_for"] <= now for c in inp.pending_callbacks)
    if not due_cb:
        contact = contact_policy(inp.calls, now, cfg)
        if contact.blocked:
            reasons.append({"code": "ATTEMPT_LIMIT" if contact.attempt_limit else "CONTACT_COOLDOWN",
                            "message": "; ".join(contact.reasons),
                            "retry_after": contact.defer_until.isoformat() if contact.defer_until else None})
        if not window_open(now, inp.window_start, inp.window_end):
            reasons.append({"code": "OUTSIDE_CALLING_WINDOW",
                            "message": f"Outside the retailer's calling window {inp.window_text}",
                            "retry_after": next_window_start(now, inp.window_start, inp.window_end).isoformat()})
    return reasons
