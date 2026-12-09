"""Exception records created during calls (or by operators): callbacks, complaints, escalations, market
insights, recommendation feedback, Do-Not-Call requests and preference updates (docs/04 §4.9).

Every record stores both real time (created_at) and business-clock time (business_at), so contact rules
stay correct when the demo clock is moved. Every change is audited.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.clock import ClockState
from app.core.errors import NotFoundError, ValidationFailed
from app.db.models import (
    CallbackTask,
    Complaint,
    DncRegistry,
    Escalation,
    MarketInsight,
    Product,
    RecommendationFeedback,
    Retailer,
    RetailerPreferenceUpdate,
)
from app.db.types import utcnow
from app.domain.enums import (
    Actor,
    CallbackStatus,
    CaseStatus,
    ComplaintCategory,
    DncSource,
    EscalationReason,
    FeedbackKind,
    FeedbackOutcome,
    InsightType,
)
from app.services.dnc import effective_dnc

_HOUR = re.compile(r"\b(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.|baje|bje|o'?clock)?\b")
_REL = re.compile(r"\b(?:in|after)?\s*(\d+|half an?|aadhe|adhe|ek|do|teen|one|two|three)\s*"
                  r"(hours?|hrs?|ghante|ghanta|minutes?|mins?|minute)\s*(?:baad|mein|later|me)?\b")
_WORDNUM = {"ek": 1, "one": 1, "do": 2, "two": 2, "teen": 3, "three": 3}
_PART_OF_DAY = {("morning", "subah", "savere"): time(10, 0), ("afternoon", "dopahar", "dopehar", "noon"): time(14, 0),
                ("evening", "shaam", "sham", "saanj"): time(17, 0), ("night", "raat", "rat"): time(18, 30)}


@dataclass
class CallbackTime:
    at: datetime | None
    interpretation: str
    explicit: bool


def parse_callback_time(text: str, now: datetime) -> CallbackTime:
    """'after 5 PM' -> today 17:00 (tomorrow if already past); 'kal subah' -> tomorrow 10:00;
    '2 ghante baad' -> now + 2 h. Returns at=None when no time can be read (the agent then asks)."""
    t = text.lower()
    m = _REL.search(t)
    if m:
        n_raw, unit = m.group(1), m.group(2)
        if n_raw.startswith(("half", "aadhe", "adhe")):
            delta = timedelta(minutes=30)
        else:
            n = int(n_raw) if n_raw.isdigit() else _WORDNUM.get(n_raw, 1)
            delta = timedelta(hours=n) if unit.startswith(("hour", "hr", "ghant")) else timedelta(minutes=n)
        return CallbackTime(now + delta, f"in {delta}", True)

    day = now.date()
    day_word = None
    if re.search(r"\b(day after tomorrow|parso|parson)\b", t):
        day, day_word = now.date() + timedelta(days=2), "day after tomorrow"
    elif re.search(r"\b(tomorrow|kal|tmrw|tomorow)\b", t):
        day, day_word = now.date() + timedelta(days=1), "tomorrow"

    part = next((v for keys, v in _PART_OF_DAY.items() if any(re.search(rf"\b{k}\b", t) for k in keys)), None)
    hm = None
    for mm in _HOUR.finditer(t):
        h, mins, suffix = int(mm.group(1)), int(mm.group(2) or 0), (mm.group(3) or "").replace(".", "")
        if h > 23 or mins > 59:
            continue
        if suffix == "pm" and h < 12:
            h += 12
        elif suffix == "am" and h == 12:
            h = 0
        elif suffix in ("", "baje", "bje", "oclock", "o'clock"):
            if suffix == "" and not (mm.group(2) or part or re.search(r"\b(at|after|around|by|baad|ke baad)\b", t)):
                continue  # a bare number is not a time
            if part in (time(14, 0), time(17, 0), time(18, 30)) and h < 12:
                h += 12
            elif part is None and 1 <= h <= 7:
                h += 12  # business hours: "5 baje" means 17:00
        hm = time(h, mins)
        break
    if hm is None and part is not None:
        hm = part
    if hm is None and day_word is None:
        return CallbackTime(None, "no time given", False)
    if hm is None:
        hm = time(11, 0)
    at = datetime.combine(day, hm, tzinfo=now.tzinfo)
    if at <= now and day_word is None:
        at += timedelta(days=1)
        return CallbackTime(at, f"tomorrow at {hm:%H:%M} (that time has already passed today)", True)
    return CallbackTime(at, f"{day_word or 'today'} at {hm:%H:%M}", True)


def _retailer(session: Session, retailer_id: str) -> Retailer:
    r = session.get(Retailer, retailer_id)
    if r is None:
        raise NotFoundError(f"Retailer {retailer_id} not found")
    return r


def create_callback(session: Session, clock: ClockState, *, retailer_id: str, call_id: str | None,
                    requested_text: str | None, scheduled_for: datetime | None = None, reason: str | None = None,
                    actor: Actor = Actor.AGENT) -> CallbackTask:
    _retailer(session, retailer_id)
    interp = None
    if scheduled_for is None:
        parsed = parse_callback_time(requested_text or "", clock.now)
        if parsed.at is None:
            raise ValidationFailed("No callback time could be read; ask the retailer when to call back",
                                   details={"requested_text": requested_text})
        scheduled_for, interp = parsed.at, parsed.interpretation
    elif scheduled_for.tzinfo is None:
        scheduled_for = scheduled_for.replace(tzinfo=clock.now.tzinfo)
    cb = CallbackTask(retailer_id=retailer_id, call_id=call_id, requested_text=requested_text,
                      scheduled_for=scheduled_for, status=CallbackStatus.PENDING, reason=reason or interp,
                      business_at=clock.now)
    session.add(cb)
    session.flush()
    audit(session, actor=actor, action="CALLBACK_CREATED", entity_type="callback_task", entity_id=str(cb.id),
          call_id=call_id, payload={"scheduled_for": scheduled_for.isoformat(), "requested_text": requested_text})
    return cb


def create_complaint(session: Session, clock: ClockState, *, retailer_id: str, call_id: str | None,
                     category: str, description: str, related_order_ref: str | None = None,
                     actor: Actor = Actor.AGENT) -> Complaint:
    _retailer(session, retailer_id)
    try:
        cat = ComplaintCategory(category)
    except ValueError as exc:
        raise ValidationFailed(f"Unknown complaint category {category}") from exc
    if not description.strip():
        raise ValidationFailed("A complaint needs a description")
    c = Complaint(retailer_id=retailer_id, call_id=call_id, category=cat, description=description.strip(),
                  related_order_ref=related_order_ref, business_at=clock.now)
    session.add(c)
    session.flush()
    audit(session, actor=actor, action="COMPLAINT_CREATED", entity_type="complaint", entity_id=str(c.id),
          call_id=call_id, payload={"category": cat.value})
    return c


def create_escalation(session: Session, clock: ClockState, *, retailer_id: str, call_id: str | None, reason: str,
                      details: str | None = None, actor: Actor = Actor.AGENT) -> Escalation:
    _retailer(session, retailer_id)
    try:
        rsn = EscalationReason(reason)
    except ValueError as exc:
        raise ValidationFailed(f"Unknown escalation reason {reason}") from exc
    e = Escalation(retailer_id=retailer_id, call_id=call_id, reason=rsn, details=details, business_at=clock.now)
    session.add(e)
    session.flush()
    audit(session, actor=actor, action="ESCALATION_CREATED", entity_type="escalation", entity_id=str(e.id),
          call_id=call_id, payload={"reason": rsn.value, "details": details})
    return e


def record_insight(session: Session, clock: ClockState, *, retailer_id: str, call_id: str | None, insight_type: str,
                   text: str, actor: Actor = Actor.AGENT) -> MarketInsight:
    _retailer(session, retailer_id)
    try:
        it = InsightType(insight_type)
    except ValueError as exc:
        raise ValidationFailed(f"Unknown insight type {insight_type}") from exc
    m = MarketInsight(retailer_id=retailer_id, call_id=call_id, insight_type=it, text=text.strip(), business_at=clock.now)
    session.add(m)
    session.flush()
    audit(session, actor=actor, action="INSIGHT_RECORDED", entity_type="market_insight", entity_id=str(m.id),
          call_id=call_id, payload={"type": it.value})
    return m


def record_feedback(session: Session, clock: ClockState, *, retailer_id: str, call_id: str | None, sku_id: str,
                    kind: str, outcome: str, note: str | None = None, actor: Actor = Actor.AGENT) -> RecommendationFeedback:
    _retailer(session, retailer_id)
    if session.get(Product, sku_id) is None:
        raise NotFoundError(f"Product {sku_id} not found")
    try:
        k, o = FeedbackKind(kind), FeedbackOutcome(outcome)
    except ValueError as exc:
        raise ValidationFailed(f"Unknown feedback kind/outcome {kind}/{outcome}") from exc
    f = RecommendationFeedback(retailer_id=retailer_id, call_id=call_id, sku_id=sku_id, kind=k, outcome=o, note=note,
                               business_at=clock.now)
    session.add(f)
    session.flush()
    audit(session, actor=actor, action="RECOMMENDATION_FEEDBACK", entity_type="recommendation_feedback",
          entity_id=str(f.id), call_id=call_id, payload={"sku_id": sku_id, "kind": k.value, "outcome": o.value})
    return f


def request_dnc(session: Session, *, retailer_id: str, call_id: str | None, source: DncSource, reason: str | None,
                actor: Actor = Actor.AGENT) -> DncRegistry:
    """Append-only. A call can only SET Do-Not-Call; it can never clear it."""
    _retailer(session, retailer_id)
    row = DncRegistry(retailer_id=retailer_id, is_dnc=True, source=source, reason=reason, call_id=call_id)
    session.add(row)
    session.flush()
    audit(session, actor=actor, action="DNC_SET", entity_type="retailer", entity_id=retailer_id, call_id=call_id,
          payload={"source": source.value, "reason": reason})
    return row


def clear_dnc_by_operator(session: Session, *, retailer_id: str, reason: str) -> DncRegistry:
    """Only an operator can lift DNC (e.g. documented re-consent); recorded as a new registry entry."""
    if not reason or not reason.strip():
        raise ValidationFailed("Lifting Do-Not-Call requires a documented reason (e.g. written re-consent)")
    if not effective_dnc(session, retailer_id).is_dnc:
        raise ValidationFailed(f"{retailer_id} is not on Do-Not-Call")
    row = DncRegistry(retailer_id=retailer_id, is_dnc=False, source=DncSource.OPERATOR, reason=reason)
    session.add(row)
    session.flush()
    audit(session, actor=Actor.OPERATOR, action="DNC_CLEARED", entity_type="retailer", entity_id=retailer_id,
          payload={"reason": reason})
    return row


def record_preference_update(session: Session, *, retailer_id: str, call_id: str | None, field: str, new_value: str,
                             old_value: str | None = None, actor: Actor = Actor.AGENT) -> RetailerPreferenceUpdate:
    if field not in ("preferred_language", "calling_window"):
        raise ValidationFailed("Only preferred_language and calling_window can be updated from a call")
    u = RetailerPreferenceUpdate(retailer_id=retailer_id, field=field, old_value=old_value, new_value=new_value,
                                 call_id=call_id)
    session.add(u)
    session.flush()
    audit(session, actor=actor, action="PREFERENCE_UPDATE_REQUESTED", entity_type="retailer", entity_id=retailer_id,
          call_id=call_id, payload={"field": field, "new_value": new_value})
    return u


def set_case_status(session: Session, model, case_id: int, status: str, note: str | None = None) -> object:
    row = session.get(model, case_id)
    if row is None:
        raise NotFoundError(f"{model.__tablename__} {case_id} not found")
    if model is CallbackTask:
        row.status = CallbackStatus(status)
    else:
        row.status = CaseStatus(status)
        if model is Complaint and note:
            row.resolution_note = note
    if status in ("RESOLVED", "DONE", "CANCELLED", "MISSED"):
        row.resolved_at = utcnow()
    audit(session, actor=Actor.OPERATOR, action=f"{model.__tablename__.upper()}_STATUS", entity_type=model.__tablename__,
          entity_id=str(case_id), payload={"status": status, "note": note})
    return row
