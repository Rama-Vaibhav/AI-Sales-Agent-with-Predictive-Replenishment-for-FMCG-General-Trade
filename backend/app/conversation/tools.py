"""Tool gateway (docs/02 §2.5): the only path from a conversation engine to the domain.

For every call it (1) checks the tool exists, (2) validates the arguments with Pydantic (extra fields forbidden),
(3) checks the tool is permitted in the call's current state, (4) runs the deterministic service with the
retailer bound by the server (no tool takes a retailer_id), (5) applies the resulting state transition, and
(6) persists the call as a `tool` message plus an audit row, then commits. Rejections are audited and returned as
structured errors the model can recover from. The same gateway serves the Claude and the rule-based engines.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.config import IntelligenceConfig
from app.core.audit import audit
from app.core.clock import ClockState
from app.core.errors import DomainError, InsufficientStock, NotFoundError, StateConflict, ValidationFailed
from app.db.models import (
    CallSession,
    ConversationMessage,
    Product,
    PurchaseEvent,
    PurchaseHistorySnapshot,
    RecommendationFeedback,
    ReplenishmentPrediction,
    Retailer,
)
from app.domain.enums import Actor, CallState, DncSource, EscalationReason
from app.services import exceptions as exc_svc
from app.services import orders as order_svc
from app.services.catalog import list_products, product_label, resolve_product
from app.services.confirmation import (
    NEGATE,
    STRONG,
    WEAK,
    _any,
    classify_confirmation,
    normalise_text,
    quote_in_message,
)
from app.services.inventory import get_inventory, list_distributor_inventory
from app.services.quantity import normalise_quantity
from app.services.retailers import get_history

from . import state_machine as sm
from .language import script_language

log = logging.getLogger("app.conversation.tools")
S = CallState
MIN_STT_CONFIDENCE = 0.6


# --------------------------------------------------------------------------- argument models
class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(_Args):
    pass


class VerifyArgs(_Args):
    answer: Literal["CONFIRMED", "DENIED", "UNCLEAR"]
    evidence_quote: str


class SkuOptional(_Args):
    sku_id: str | None = None


class SearchArgs(_Args):
    query: str


class CatalogArgs(_Args):
    brand: str | None = None
    category: str | None = None


class SkuArgs(_Args):
    sku_id: str


class PriceItem(_Args):
    sku_id: str
    quantity_units: int


class PriceArgs(_Args):
    items: list[PriceItem]


class AddItemArgs(_Args):
    sku_id: str
    quantity_expression: str
    source: Literal["RETAILER_REQUEST", "REPLENISHMENT_SUGGESTION", "CROSS_SELL"] = "RETAILER_REQUEST"


class UpdateItemArgs(_Args):
    sku_id: str
    quantity_expression: str


class ConfirmArgs(_Args):
    summary_version: int
    affirmation_quote: str
    retailer_reply_classification: Literal["STRONG_AFFIRM", "WEAK_ACK", "NEGATE", "CORRECTION", "UNCLEAR"]


class CallbackArgs(_Args):
    requested_time_text: str
    reason: str | None = None


class ComplaintArgs(_Args):
    category: Literal["WRONG_QUANTITY", "WRONG_PRODUCT", "DAMAGED", "DELIVERY", "PRICING", "OTHER"]
    description: str
    related_order_ref: str | None = None


class EscalationArgs(_Args):
    reason: Literal["HUMAN_REQUESTED", "DISCOUNT_REQUEST", "UNSUPPORTED_QUERY", "COMPLAINT", "LANGUAGE_UNSUPPORTED"]
    details: str


class InsightArgs(_Args):
    insight_type: Literal["COMPETITOR_PROMOTION", "DEMAND_SIGNAL", "PRICE_FEEDBACK", "OTHER"]
    text: str


class FeedbackArgs(_Args):
    sku_id: str
    kind: Literal["REPLENISHMENT", "CROSS_SELL", "TRADE_UP", "ASSORTMENT_GAP"]
    outcome: Literal["ACCEPTED", "DECLINED", "DEFERRED"]
    note: str | None = None


class PreferenceArgs(_Args):
    field: Literal["preferred_language", "calling_window"]
    new_value: str


class DncArgs(_Args):
    reason: str


class NotInterestedArgs(_Args):
    note: str


class CompleteArgs(_Args):
    outcome: Literal["ORDER_PLACED", "NO_ORDER", "CALLBACK", "DECLINED", "DNC", "WRONG_PERSON", "UNVERIFIED",
                     "ESCALATED", "COMPLAINT"]


# --------------------------------------------------------------------------- JSON schemas (strict tool use)
def _nullable(t: str) -> dict:
    return {"anyOf": [{"type": t}, {"type": "null"}]}


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required if required is not None else list(props),
            "additionalProperties": False}


_STR = {"type": "string"}
TOOL_DEFS: list[dict] = [
    {"name": "verify_retailer_identity",
     "description": "Record whether the person who answered confirmed they are from the retailer's store. "
                    "evidence_quote must be copied word for word from the retailer's latest message. "
                    "No retailer data is available before this succeeds.",
     "input_schema": _obj({"answer": {"type": "string", "enum": ["CONFIRMED", "DENIED", "UNCLEAR"]},
                           "evidence_quote": _STR})},
    {"name": "get_retailer_profile", "description": "Store profile and preferences of the retailer on this call.",
     "input_schema": _obj({})},
    {"name": "get_purchase_history",
     "description": "Products this retailer has bought: last order date and quantity, previous quantity, average "
                    "monthly quantity.", "input_schema": _obj({})},
    {"name": "get_replenishment_predictions",
     "description": "Current reorder predictions (expected date, suggested quantity, confidence, explanation). "
                    "Predictions are hypotheses to check with the retailer, never facts about their shelf.",
     "input_schema": _obj({"sku_id": _nullable("string")}, [])},
    {"name": "get_next_best_action", "description": "Why this call was made: action, objectives and reasons.",
     "input_schema": _obj({})},
    {"name": "get_recommendations",
     "description": "Replenishment talking points and the single validated cross-sell candidate (if any, and only "
                    "if not already declined).", "input_schema": _obj({})},
    {"name": "search_products",
     "description": "Find catalogue products from the retailer's words (brand, product, pack size, Hinglish). "
                    "Returns ranked candidates and whether the choice is ambiguous. Never guess between candidates: "
                    "ask the retailer.", "input_schema": _obj({"query": _STR})},
    {"name": "get_product_catalog", "description": "Catalogue list with billing prices, packs and MOQ.",
     "input_schema": _obj({"brand": _nullable("string"), "category": _nullable("string")}, [])},
    {"name": "get_inventory",
     "description": "Available-to-promise stock of one SKU at the retailer's own distributor, with freshness.",
     "input_schema": _obj({"sku_id": _STR})},
    {"name": "calculate_order_price", "description": "Billing-price total for items (no discounts exist).",
     "input_schema": _obj({"items": {"type": "array", "items": _obj({"sku_id": _STR,
                                                                     "quantity_units": {"type": "integer"}})}})},
    {"name": "create_order_draft", "description": "Open (or return) the order draft for this call.",
     "input_schema": _obj({})},
    {"name": "add_order_item",
     "description": "Add a line. quantity_expression is the retailer's own words for the quantity (e.g. '10', "
                    "'2 dozen', 'same as last time', '2 boxes'). The server normalises it, checks MOQ and stock at "
                    "the mapped distributor, and returns a clarifying question if the quantity is unclear. If an "
                    "existing line has this SKU it is updated.",
     "input_schema": _obj({"sku_id": _STR, "quantity_expression": _STR,
                           "source": {"type": "string",
                                      "enum": ["RETAILER_REQUEST", "REPLENISHMENT_SUGGESTION", "CROSS_SELL"]}})},
    {"name": "update_order_item", "description": "Change the quantity of a line already in the draft.",
     "input_schema": _obj({"sku_id": _STR, "quantity_expression": _STR})},
    {"name": "remove_order_item", "description": "Remove a line from the draft.",
     "input_schema": _obj({"sku_id": _STR})},
    {"name": "validate_order", "description": "Check the whole draft (non-empty, MOQ, stock, prices).",
     "input_schema": _obj({})},
    {"name": "get_order_summary",
     "description": "Validate and produce the canonical read-back of the current draft version. You must read "
                    "every quantity and the total back to the retailer and ask an explicit yes/no question before "
                    "any confirmation.", "input_schema": _obj({})},
    {"name": "confirm_order",
     "description": "Place the order. Only after the read-back of this exact version, when the retailer's latest "
                    "message explicitly says yes. affirmation_quote must be copied word for word from that "
                    "message. A bare 'ok' or 'hmm' is not a confirmation: ask a clear yes/no question instead.",
     "input_schema": _obj({"summary_version": {"type": "integer"}, "affirmation_quote": _STR,
                           "retailer_reply_classification": {
                               "type": "string",
                               "enum": ["STRONG_AFFIRM", "WEAK_ACK", "NEGATE", "CORRECTION", "UNCLEAR"]}})},
    {"name": "create_callback",
     "description": "Schedule a callback. requested_time_text is the retailer's own words for when (e.g. 'after 5 "
                    "PM', 'kal subah'). If they gave no time, ask for one first.",
     "input_schema": _obj({"requested_time_text": _STR, "reason": _nullable("string")}, ["requested_time_text"])},
    {"name": "create_complaint", "description": "Record a complaint about a previous order or delivery.",
     "input_schema": _obj({"category": {"type": "string", "enum": ["WRONG_QUANTITY", "WRONG_PRODUCT", "DAMAGED",
                                                                    "DELIVERY", "PRICING", "OTHER"]},
                           "description": _STR, "related_order_ref": _nullable("string")},
                          ["category", "description"])},
    {"name": "create_escalation",
     "description": "Hand over to the human sales team. HUMAN_REQUESTED, COMPLAINT, LANGUAGE_UNSUPPORTED and "
                    "UNSUPPORTED_QUERY stop the AI from selling on this call; DISCOUNT_REQUEST only passes the "
                    "request on (the call may continue at billing price).",
     "input_schema": _obj({"reason": {"type": "string", "enum": ["HUMAN_REQUESTED", "DISCOUNT_REQUEST",
                                                                  "UNSUPPORTED_QUERY", "COMPLAINT",
                                                                  "LANGUAGE_UNSUPPORTED"]},
                           "details": _STR})},
    {"name": "record_market_insight",
     "description": "Note market information the retailer shares (e.g. a competitor promotion).",
     "input_schema": _obj({"insight_type": {"type": "string", "enum": ["COMPETITOR_PROMOTION", "DEMAND_SIGNAL",
                                                                        "PRICE_FEEDBACK", "OTHER"]},
                           "text": _STR})},
    {"name": "record_recommendation_feedback",
     "description": "Record the retailer's response to a recommendation (e.g. cross-sell declined, or 'stock is "
                    "enough' = DEFERRED).",
     "input_schema": _obj({"sku_id": _STR, "kind": {"type": "string", "enum": ["REPLENISHMENT", "CROSS_SELL",
                                                                                "TRADE_UP", "ASSORTMENT_GAP"]},
                           "outcome": {"type": "string", "enum": ["ACCEPTED", "DECLINED", "DEFERRED"]},
                           "note": _nullable("string")}, ["sku_id", "kind", "outcome"])},
    {"name": "request_preference_update",
     "description": "Note a change the retailer asks for in their preferred language or calling time.",
     "input_schema": _obj({"field": {"type": "string", "enum": ["preferred_language", "calling_window"]},
                           "new_value": _STR})},
    {"name": "record_not_interested",
     "description": "The retailer is not interested today. Respect it at once (no pushing). You may then ask once "
                    "whether another time would suit; if they agree, call create_callback.",
     "input_schema": _obj({"note": _STR})},
    {"name": "update_do_not_call",
     "description": "The retailer asked not to be called again. Sets Do-Not-Call; after this only a polite close "
                    "is allowed.", "input_schema": _obj({"reason": _STR})},
    {"name": "complete_call",
     "description": "End the call after your closing sentence. Any unconfirmed draft is abandoned, never placed.",
     "input_schema": _obj({"outcome": {"type": "string", "enum": ["ORDER_PLACED", "NO_ORDER", "CALLBACK",
                                                                   "DECLINED", "DNC", "WRONG_PERSON", "UNVERIFIED",
                                                                   "ESCALATED", "COMPLAINT"]}})},
]
TOOL_NAMES = [t["name"] for t in TOOL_DEFS]


# --------------------------------------------------------------------------- per-turn scratch
@dataclass
class TurnScratch:
    summary: dict | None = None  # canonical summary produced this turn
    events: list[dict] = field(default_factory=list)
    tool_calls: int = 0


def _money_set(values) -> list[str]:
    out = []
    for v in values:
        if v is None:
            continue
        out.append(str(Decimal(str(v)).quantize(Decimal("0.01"))))
    return out


class Gateway:
    def __init__(self, session: Session, engine: Engine, clock: ClockState, cfg: IntelligenceConfig,
                 call: CallSession, latest_retailer: ConversationMessage | None, *, actor: Actor = Actor.LLM):
        self.s = session
        self.engine = engine
        self.clock = clock
        self.cfg = cfg
        self.call = call
        self.latest = latest_retailer
        self.actor = actor
        self.turn = TurnScratch()
        self.retailer: Retailer = session.get(Retailer, call.retailer_id)
        self._handlers: dict[str, tuple[type[_Args], Callable[[Any], dict]]] = {
            "verify_retailer_identity": (VerifyArgs, self._verify),
            "get_retailer_profile": (NoArgs, self._profile),
            "get_purchase_history": (NoArgs, self._history),
            "get_replenishment_predictions": (SkuOptional, self._predictions),
            "get_next_best_action": (NoArgs, self._nba),
            "get_recommendations": (NoArgs, self._recommendations),
            "search_products": (SearchArgs, self._search),
            "get_product_catalog": (CatalogArgs, self._catalog),
            "get_inventory": (SkuArgs, self._inventory),
            "calculate_order_price": (PriceArgs, self._price),
            "create_order_draft": (NoArgs, self._create_draft),
            "add_order_item": (AddItemArgs, self._add_item),
            "update_order_item": (UpdateItemArgs, self._update_item),
            "remove_order_item": (SkuArgs, self._remove_item),
            "validate_order": (NoArgs, self._validate),
            "get_order_summary": (NoArgs, self._summary),
            "confirm_order": (ConfirmArgs, self._confirm),
            "create_callback": (CallbackArgs, self._callback),
            "create_complaint": (ComplaintArgs, self._complaint),
            "create_escalation": (EscalationArgs, self._escalation),
            "record_market_insight": (InsightArgs, self._insight),
            "record_recommendation_feedback": (FeedbackArgs, self._feedback),
            "request_preference_update": (PreferenceArgs, self._preference),
            "record_not_interested": (NotInterestedArgs, self._not_interested),
            "update_do_not_call": (DncArgs, self._dnc),
            "complete_call": (CompleteArgs, self._complete),
        }

    # ------------------------------------------------------------------ session data helpers
    @property
    def sd(self) -> dict:
        if self.call.session_data is None:
            self.call.session_data = {}
        return self.call.session_data

    def put(self, **kw) -> None:
        self.sd.update(kw)
        flag_modified(self.call, "session_data")

    def allow_amounts(self, *values) -> None:
        cur = set(self.sd.get("allowed_amounts", []))
        cur.update(_money_set(values))
        self.put(allowed_amounts=sorted(cur))

    @property
    def state(self) -> CallState:
        return CallState(self.call.state)

    def move(self, to: CallState, trigger: str) -> bool:
        """Transition if legal from here (via REQUIREMENT_DISCOVERY when needed); otherwise stay."""
        if self.state == to:
            return True
        if sm.can_transition(self.state, to):
            return sm.transition(self.s, self.call, to, trigger)
        if sm.can_transition(self.state, S.REQUIREMENT_DISCOVERY) and sm.can_transition(S.REQUIREMENT_DISCOVERY, to):
            sm.transition(self.s, self.call, S.REQUIREMENT_DISCOVERY, trigger)
            return sm.transition(self.s, self.call, to, trigger)
        return False

    def draft(self):
        return order_svc.open_draft_for_call(self.s, self.call.call_id)

    # ------------------------------------------------------------------ entry point
    def execute(self, name: str, args: dict | None) -> dict:
        before = self.state
        args = args or {}
        self.turn.tool_calls += 1
        if name not in self._handlers:
            result = {"ok": False, "error": "UNKNOWN_TOOL", "message": f"No tool named {name}"}
            return self._finish(name, args, result, before, rejected=True)
        model, handler = self._handlers[name]
        try:
            parsed = model.model_validate(args)
        except ValidationError as e:
            result = {"ok": False, "error": "INVALID_ARGUMENTS",
                      "message": "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())}
            return self._finish(name, args, result, before, rejected=True)
        if not sm.tool_allowed(name, before):
            result = {"ok": False, "error": "TOOL_NOT_ALLOWED_IN_STATE",
                      "message": f"{name} is not allowed in state {before.value}",
                      "allowed_tools": sm.allowed_tools(before)}
            return self._finish(name, args, result, before, rejected=True)
        try:
            result = handler(parsed)
        except DomainError as e:
            self.s.rollback()  # nothing from a failed tool is kept
            result = {"ok": False, "error": e.code, "message": e.message, "details": e.details}
        except Exception as e:  # a bug must not silently corrupt the call
            self.s.rollback()
            log.exception("Tool %s failed", name)
            result = {"ok": False, "error": "TOOL_ERROR", "message": f"{type(e).__name__}"}
        return self._finish(name, args, result, before)

    def _finish(self, name: str, args: dict, result: dict, before: CallState, rejected: bool = False) -> dict:
        result.setdefault("ok", True)
        if before == S.GREETING and result["ok"] and name in sm.SALES_TOOLS and self.state == S.GREETING:
            sm.transition(self.s, self.call, S.REQUIREMENT_DISCOVERY, f"retailer engaged ({name})")
        result["call_state"] = self.state.value
        result["allowed_tools_now"] = sm.allowed_tools(self.state)
        seq = (self.s.scalar(select(func.max(ConversationMessage.seq)).where(
            ConversationMessage.call_id == self.call.call_id)) or 0) + 1
        self.s.add(ConversationMessage(call_id=self.call.call_id, seq=seq, role="tool", tool_name=name,
                                       tool_args=args, tool_result=_jsonable(result), state_before=before.value,
                                       state_after=self.state.value))
        audit(self.s, actor=self.actor, action="TOOL_REJECTED" if rejected or not result["ok"] else "TOOL_CALL",
              entity_type="call", entity_id=self.call.call_id, call_id=self.call.call_id,
              payload={"tool": name, "args": _jsonable(args), "ok": result["ok"], "error": result.get("error")})
        self.s.commit()
        return result

    # ------------------------------------------------------------------ verification
    def _verify(self, a: VerifyArgs) -> dict:
        text = self.latest.text if self.latest else ""
        if a.answer != "UNCLEAR" and not quote_in_message(a.evidence_quote, text):
            raise ValidationFailed("evidence_quote must be copied from the retailer's latest message")
        lex = identity_lexicon(text, self.retailer.name)
        answer = a.answer
        if answer == "CONFIRMED" and lex == "DENIED":
            answer = "UNCLEAR"  # the lexicon can veto a confirmation, never create one
        if answer == "CONFIRMED":
            self.call.verified_at = self.clock.now
            sm.transition(self.s, self.call, S.GREETING, "identity confirmed")
            ctx = self.call.context_snapshot or {}
            self.allow_amounts(*[o.get("billing_price_inr") for o in ctx.get("replenishment_opportunities", [])],
                               (ctx.get("cross_sell_candidate") or {}).get("billing_price_inr"))
            return {"verified": True, "result": "VERIFIED", "call_context": ctx,
                    "next": "Introduce the purpose of the call and ask if they have two minutes."}
        if answer == "DENIED":
            self.put(pending_completion="WRONG_PERSON")
            return {"verified": False, "result": "WRONG_PERSON",
                    "next": "Apologise and close politely. Do not mention any product, order or history."}
        attempts = int(self.sd.get("verify_attempts", 0)) + 1
        self.put(verify_attempts=attempts)
        if attempts >= 3:
            self.put(pending_completion="UNVERIFIED")
            return {"verified": False, "result": "UNVERIFIED",
                    "next": "Identity could not be confirmed. Close politely without disclosing anything."}
        return {"verified": False, "result": "UNCLEAR", "attempt": attempts,
                "next": "Ask again, politely, whether you are speaking with someone from the store."}

    # ------------------------------------------------------------------ read-only data (after verification)
    def _profile(self, _: NoArgs) -> dict:
        ctx = self.call.context_snapshot or {}
        return {"retailer": ctx.get("retailer"), "distributor_id": ctx.get("distributor_id"),
                "open_items": ctx.get("open_items")}

    def _history(self, _: NoArgs) -> dict:
        rows, events = get_history(self.s, self.clock, self.call.retailer_id)
        hist = [{"sku_id": r.snapshot.sku_id, "product": product_label(r.product),
                 "last_order_date": r.snapshot.order_date.isoformat(), "last_qty": r.snapshot.last_qty,
                 "previous_qty": r.snapshot.prev_qty, "avg_monthly_qty": r.snapshot.avg_monthly_qty,
                 "days_since_last_order": r.days_since} for r in rows]
        proto = [{"sku_id": e.sku_id, "date": e.event_date.isoformat(), "qty": e.quantity_units,
                  "source": e.source.value} for e in events if e.order_id]
        return {"history": hist, "prototype_orders": proto,
                "note": "Workbook history is one dated last order per product; quantities in selling units."}

    def _predictions(self, a: SkuOptional) -> dict:
        stmt = select(ReplenishmentPrediction).where(ReplenishmentPrediction.retailer_id == self.call.retailer_id,
                                                     ReplenishmentPrediction.is_current.is_(True))
        if a.sku_id:
            stmt = stmt.where(ReplenishmentPrediction.sku_id == a.sku_id)
        out = []
        for p in self.s.scalars(stmt.order_by(ReplenishmentPrediction.days_until_due)):
            out.append({"sku_id": p.sku_id, "status": p.replenishment_status.value,
                        "expected_reorder_date": p.expected_reorder_date.isoformat() if p.expected_reorder_date else None,
                        "days_until_due": p.days_until_due, "suggested_qty": p.suggested_qty,
                        "fulfillable_qty": p.fulfillable_qty, "confidence": p.confidence_level.value,
                        "explanation": p.explanation})
        return {"predictions": out, "note": "Hypotheses to check with the retailer, not facts about their shelf."}

    def _nba(self, _: NoArgs) -> dict:
        return {"next_best_action": (self.call.context_snapshot or {}).get("nba")}

    def _recommendations(self, _: NoArgs) -> dict:
        ctx = self.call.context_snapshot or {}
        cross = ctx.get("cross_sell_candidate")
        if cross and (self.sd.get("cross_sell_declined") or self.sd.get("cross_sell_done")):
            cross = None
        return {"replenishment": ctx.get("replenishment_opportunities", []), "cross_sell_candidate": cross,
                "cross_sell_rule": "At most one cross-sell, after the replenishment lines; accept a refusal at once."}

    def _search(self, a: SearchArgs) -> dict:
        bought = {s for (s,) in self.s.execute(select(PurchaseHistorySnapshot.sku_id).where(
            PurchaseHistorySnapshot.retailer_id == self.call.retailer_id))}
        r = resolve_product(self.s, a.query, history_skus=bought)
        out = r.as_dict()
        self.allow_amounts(*[c["billing_price_inr"] for c in out["candidates"]])
        if r.status == "RESOLVED":
            self.put(selected_sku=r.selected_sku, pending_clarification=None)
            self.move(S.QUANTITY_CLARIFICATION, f"product resolved {r.selected_sku}")
        else:
            self.put(pending_clarification={"type": "PRODUCT", "query": a.query,
                                            "candidates": [c["sku_id"] for c in out["candidates"]]})
            self.move(S.PRODUCT_IDENTIFICATION, f"product {r.status.lower()}")
        return out

    def _catalog(self, a: CatalogArgs) -> dict:
        items = [{"sku_id": p.sku_id, "product": product_label(p), "brand": p.brand, "category": p.category,
                  "billing_price_inr": str(p.billing_price_inr), "selling_unit": p.selling_unit, "moq": p.moq_units}
                 for p in list_products(self.s, a.brand, a.category)]
        self.allow_amounts(*[i["billing_price_inr"] for i in items])
        return {"products": items}

    def _inventory(self, a: SkuArgs) -> dict:
        p = self.s.get(Product, a.sku_id)
        if p is None:
            raise NotFoundError(f"Product {a.sku_id} not found")
        v = get_inventory(self.s, self.clock, self.cfg, self.retailer.distributor_id, a.sku_id)
        return {"sku_id": a.sku_id, "product": product_label(p), "distributor_id": v.distributor_id,
                "available_units": v.atp_units, "stock_status": v.stock_status, "freshness": v.freshness,
                "disclosure": v.disclosure}

    def _price(self, a: PriceArgs) -> dict:
        out = order_svc.price_lines(self.s, [(i.sku_id, i.quantity_units) for i in a.items])
        self.allow_amounts(out["total_inr"], *[x["unit_price_inr"] for x in out["lines"]],
                           *[x["line_total_inr"] for x in out["lines"]], *[x["mrp_inr"] for x in out["lines"]])
        return out

    # ------------------------------------------------------------------ order drafting
    def _create_draft(self, _: NoArgs) -> dict:
        d = order_svc.create_draft(self.s, retailer_id=self.call.retailer_id, call_id=self.call.call_id,
                                   actor=self.actor)
        self.put(draft_id=d.id)
        return {"draft_id": d.id, "version": d.version, "status": d.status.value, "lines": len(d.items)}

    def _last_qty(self, sku_id: str) -> int | None:
        e = self.s.scalars(select(PurchaseEvent.quantity_units).where(
            PurchaseEvent.retailer_id == self.call.retailer_id, PurchaseEvent.sku_id == sku_id)
            .order_by(PurchaseEvent.event_date.desc(), PurchaseEvent.id.desc())).first()
        if e is not None:
            return e
        return self.s.scalars(select(PurchaseHistorySnapshot.last_qty).where(
            PurchaseHistorySnapshot.retailer_id == self.call.retailer_id,
            PurchaseHistorySnapshot.sku_id == sku_id)).first()

    def _normalise(self, p: Product, expression: str):
        stt = self.latest.stt_confidence if self.latest else None
        return normalise_quantity(expression, selling_unit=p.selling_unit, pack_base_qty=p.pack_base_qty,
                                  pack_base_uom=p.pack_base_uom, pack_label=order_svc.label(p),
                                  last_qty=self._last_qty(p.sku_id), stt_confidence=stt,
                                  min_stt_confidence=MIN_STT_CONFIDENCE)

    def _original_expression(self, sku_id: str, expression: str) -> str:
        """Keep the retailer's first wording when a quantity was clarified (e.g. '2 boxes (clarified: 24)')."""
        pc = self.sd.get("pending_clarification") or {}
        first = pc.get("expression")
        if pc.get("type") == "QUANTITY" and pc.get("sku_id") == sku_id and first and first != expression:
            return f"{first} (clarified: {expression})"[:200]
        return expression[:200]

    def _after_edit_state(self, was: CallState) -> CallState:
        return S.ORDER_REVIEW if was in (S.ORDER_REVIEW, S.AWAITING_CONFIRMATION) else S.ORDER_DRAFT

    def _alternative(self, p: Product) -> dict | None:
        """One in-stock alternative: same product line first, then same category; retailer's history first."""
        stock = {v.sku_id: v for v in list_distributor_inventory(self.s, self.clock, self.cfg,
                                                                 self.retailer.distributor_id)}
        bought = {s for (s,) in self.s.execute(select(PurchaseHistorySnapshot.sku_id).where(
            PurchaseHistorySnapshot.retailer_id == self.call.retailer_id))}
        best = None
        for q in list_products(self.s):
            v = stock.get(q.sku_id)
            if q.sku_id == p.sku_id or v is None or v.atp_units <= 0:
                continue
            rank = (0 if q.product_name == p.product_name else 1 if q.category == p.category else 9,
                    0 if q.sku_id in bought else 1, q.sku_id)
            if rank[0] < 9 and (best is None or rank < best[0]):
                best = (rank, q, v)
        if best is None:
            return None
        _, q, v = best
        self.allow_amounts(q.billing_price_inr)
        return {"sku_id": q.sku_id, "product": product_label(q), "available_units": v.atp_units,
                "billing_price_inr": str(q.billing_price_inr)}

    def _line_result(self, d, item, p: Product, interpretation: str | None) -> dict:
        total = sum((i.line_total_inr for i in d.items), Decimal("0.00"))
        self.allow_amounts(item.unit_price_inr, item.line_total_inr, total)
        return {"draft_id": d.id, "version": d.version, "status": d.status.value,
                "line": {"sku_id": item.sku_id, "product": product_label(p), "quantity_units": item.quantity_units,
                         "unit": order_svc.unit_word(p, item.quantity_units), "interpretation": interpretation,
                         "unit_price_inr": str(item.unit_price_inr), "line_total_inr": str(item.line_total_inr)},
                "draft_total_inr": str(total.quantize(Decimal("0.01"))), "line_count": len(d.items)}

    def _quantity_or_question(self, p: Product, expression: str) -> tuple[int | None, dict | None, str | None]:
        q = self._normalise(p, expression)
        if q.status == "OK":
            return q.units, None, q.interpretation
        prev = self.sd.get("pending_clarification") or {}
        first = prev.get("expression") if prev.get("type") == "QUANTITY" and prev.get("sku_id") == p.sku_id else None
        self.put(selected_sku=p.sku_id, pending_clarification={"type": "QUANTITY", "sku_id": p.sku_id,
                                                               "expression": first or expression,
                                                               "reason": q.reason_code, "units": q.units})
        code = "QUANTITY_NEEDS_CONFIRMATION" if q.status == "CONFIRM" else "QUANTITY_NEEDS_CLARIFICATION"
        return None, {"ok": False, "error": code, "reason_code": q.reason_code, "question": q.question,
                      "interpretation": q.interpretation, "proposed_units": q.units,
                      "next": ("Ask the retailer to confirm the converted quantity; if they agree, call "
                               "add_order_item again with the number of units." if q.status == "CONFIRM" else
                               "Ask the question; do not add the line until the retailer gives a clear number.")}, None

    def _stock_failure(self, p: Product, e: InsufficientStock, was: CallState) -> dict:
        avail = int((e.details or {}).get("available_units", 0))
        self.allow_amounts(p.billing_price_inr)
        if avail <= 0:
            self.move(S.REQUIREMENT_DISCOVERY if was not in (S.AWAITING_CONFIRMATION,) else S.ORDER_REVIEW,
                      f"out of stock {p.sku_id}")
            return {"ok": False, "error": "OUT_OF_STOCK", "sku_id": p.sku_id, "product": product_label(p),
                    "available_units": 0, "alternative": self._alternative(p),
                    "next": "Say it is unavailable at their distributor; offer the alternative once, without pressure."}
        self.put(pending_clarification={"type": "QUANTITY", "sku_id": p.sku_id, "reason": "INSUFFICIENT_STOCK",
                                        "available": avail})
        self.move(S.QUANTITY_CLARIFICATION if was not in (S.AWAITING_CONFIRMATION,) else S.ORDER_REVIEW,
                  f"insufficient stock {p.sku_id}")
        return {"ok": False, "error": "INSUFFICIENT_STOCK", "sku_id": p.sku_id, "product": product_label(p),
                "requested_units": (e.details or {}).get("requested_units"), "available_units": avail,
                "next": "Tell the retailer the available quantity and ask whether to take that instead. "
                        "Never reduce the quantity without their agreement."}

    def _add_item(self, a: AddItemArgs) -> dict:
        p = self.s.get(Product, a.sku_id)
        if p is None:
            raise NotFoundError(f"Product {a.sku_id} not found")
        if not self._product_on_the_table(p):
            return {"ok": False, "error": "NOT_REQUESTED_BY_RETAILER", "message": (
                f"The retailer has not asked for {product_label(p)} and your last reply did not offer it. Add a "
                "product only when the retailer asks for it or clearly agrees to your offer of it; ask first.")}
        was = self.state
        units, question, interp = self._quantity_or_question(p, a.quantity_expression)
        if question:
            if was not in (S.AWAITING_CONFIRMATION,):
                self.move(S.QUANTITY_CLARIFICATION, f"quantity unclear {p.sku_id}")
            self.put(selected_sku=p.sku_id)  # the product under discussion while the quantity is clarified
            return question
        d = self.draft() or order_svc.create_draft(self.s, retailer_id=self.call.retailer_id,
                                                   call_id=self.call.call_id, actor=self.actor)
        self.put(draft_id=d.id)
        try:
            item = order_svc.add_item(self.s, self.clock, self.cfg, d, sku_id=p.sku_id, qty=units,
                                      original_expression=self._original_expression(p.sku_id, a.quantity_expression),
                                      interpretation=interp,
                                      source=a.source, actor=self.actor)
        except InsufficientStock as e:
            self.s.rollback()
            return self._stock_failure(p, e, was)
        if was not in (S.AWAITING_CONFIRMATION, S.ORDER_REVIEW):
            self.move(S.INVENTORY_VALIDATION, f"stock checked {p.sku_id}")
        self.move(self._after_edit_state(was), f"line added {p.sku_id} v{d.version}")
        self.put(pending_clarification=None, selected_sku=None)
        if a.source == "CROSS_SELL":
            self.put(cross_sell_done=True)
            self._feedback_once(p.sku_id, "CROSS_SELL", "ACCEPTED", "added to the order on the call")
        return self._line_result(d, item, p, interp)

    def _product_on_the_table(self, p: Product) -> bool:
        """A line may be added only for a product the retailer named in their latest message, or one the agent's
        last reply offered (the retailer is answering that offer). Text in an Indic script is not checked: product
        names may be transliterated there, and the read-back plus explicit yes still protect the order."""
        retailer_text = (self.latest.text if self.latest else "") or ""
        if script_language(retailer_text) is not None or p.sku_id == self.sd.get("selected_sku"):
            return True
        last_agent = self.s.scalar(select(ConversationMessage.text).where(
            ConversationMessage.call_id == self.call.call_id, ConversationMessage.role == "agent")
            .order_by(ConversationMessage.seq.desc()).limit(1)) or ""
        for text in (retailer_text, last_agent):
            if text and p.sku_id in {c.product.sku_id for c in resolve_product(self.s, text).candidates}:
                return True
        return False

    def _update_item(self, a: UpdateItemArgs) -> dict:
        p = self.s.get(Product, a.sku_id)
        if p is None:
            raise NotFoundError(f"Product {a.sku_id} not found")
        d = self.draft()
        if d is None or not any(i.sku_id == a.sku_id for i in d.items):
            raise NotFoundError("That product is not in the order draft")
        was = self.state
        units, question, interp = self._quantity_or_question(p, a.quantity_expression)
        if question:
            self.move(S.ORDER_REVIEW if was == S.AWAITING_CONFIRMATION else S.QUANTITY_CLARIFICATION,
                      f"quantity unclear {p.sku_id}")
            return question
        try:
            item = order_svc.update_item(self.s, self.clock, self.cfg, d, sku_id=p.sku_id, qty=units,
                                         original_expression=self._original_expression(p.sku_id,
                                                                                       a.quantity_expression),
                                         interpretation=interp,
                                         actor=self.actor)
        except InsufficientStock as e:
            self.s.rollback()
            return self._stock_failure(p, e, was)
        self.move(self._after_edit_state(was), f"line updated {p.sku_id} v{d.version}")
        self.put(pending_clarification=None)
        return self._line_result(d, item, p, interp)

    def _remove_item(self, a: SkuArgs) -> dict:
        d = self.draft()
        if d is None:
            raise NotFoundError("There is no open order draft")
        was = self.state
        order_svc.remove_item(self.s, d, sku_id=a.sku_id, actor=self.actor)
        self.move(self._after_edit_state(was), f"line removed {a.sku_id} v{d.version}")
        if not d.items:
            self.move(S.REQUIREMENT_DISCOVERY, "draft is empty")
        total = sum((i.line_total_inr for i in d.items), Decimal("0.00"))
        self.allow_amounts(total)
        return {"draft_id": d.id, "version": d.version, "removed": a.sku_id, "line_count": len(d.items),
                "draft_total_inr": str(total.quantize(Decimal("0.01")))}

    def _validate(self, _: NoArgs) -> dict:
        d = self.draft()
        if d is None:
            return {"ok": False, "error": "NO_DRAFT", "message": "There is no open order draft"}
        v = order_svc.validate_draft(self.s, self.clock, self.cfg, d)
        return {"valid": v.ok, "issues": v.issues, "inventory_basis": v.inventory_basis.value,
                "disclosures": v.disclosures, "version": d.version}

    def _summary(self, _: NoArgs) -> dict:
        d = self.draft()
        if d is None or not d.items:
            return {"ok": False, "error": "EMPTY_ORDER", "message": "The order has no lines yet"}
        out = order_svc.build_summary(self.s, self.clock, self.cfg, d, mark_awaiting=True, actor=self.actor)
        if not out["ok"]:
            self.move(S.ORDER_REVIEW, "summary validation failed")
            return {"ok": False, "error": "VALIDATION_FAILED", **out}
        if self.state != S.AWAITING_CONFIRMATION:
            sm.path_to(self.s, self.call, [st for st in (S.ORDER_REVIEW, S.AWAITING_CONFIRMATION)
                                           if st != self.state], f"summary v{d.version} read back")
        self.allow_amounts(out["total_inr"], *[x["unit_price_inr"] for x in out["lines"]],
                           *[x["line_total_inr"] for x in out["lines"]])
        self.put(summary_version=d.version, summary_message_id=None)
        self.turn.summary = out
        out["next"] = ("Read this back: every product, quantity and the total, then ask explicitly whether to "
                       "place the order. canonical_text is the safe wording.")
        return out

    def _confirm(self, a: ConfirmArgs) -> dict:
        d = self.draft()
        if d is None:
            return {"ok": False, "error": "NO_DRAFT", "message": "There is no order awaiting confirmation"}
        if self.latest is None:
            raise ValidationFailed("No retailer message to confirm from")
        if not self.sd.get("summary_message_id") or self.sd.get("summary_message_id") != self.sd.get(
                "last_agent_message_id"):
            raise StateConflict("The read-back of this version must be your most recent message before confirming. "
                                "Call get_order_summary and read it back again.")
        lexicon = classify_confirmation(self.latest.text or "")
        self.s.commit()  # the confirmation runs in its own locked transaction
        try:
            res = order_svc.confirm_order(
                self.engine, self.clock, self.cfg, draft_id=d.id, summary_version=a.summary_version,
                confirmed_by="retailer_on_call", affirmation_quote=a.affirmation_quote,
                retailer_message=self.latest.text, confirmation_message_id=self.latest.id,
                model_classification=a.retailer_reply_classification if self.actor == Actor.LLM else None)
        except InsufficientStock as e:
            self.s.expire_all()
            self.move(S.ORDER_REVIEW, "stock changed at confirmation")
            self.put(summary_message_id=None)
            return {"ok": False, "error": "INSUFFICIENT_STOCK", "shortfalls": (e.details or {}).get("shortfalls"),
                    "next": "Tell the retailer what is now available and ask how to revise. Nothing was placed."}
        except ValidationFailed as e:
            self.s.expire_all()
            return {"ok": False, "error": "NOT_CONFIRMED", "message": e.message, "lexicon": lexicon,
                    "details": e.details,
                    "next": "Do not place the order. Ask a clear yes/no question: shall I place this order?"}
        self.s.expire_all()
        self.call = self.s.get(CallSession, self.call.call_id)
        sm.transition(self.s, self.call, S.ORDER_CONFIRMED, f"order {res.order.order_id} confirmed")
        orders = list(self.sd.get("orders", []))
        if res.order.order_id not in orders:
            orders.append(res.order.order_id)
        self.put(orders=orders, summary_message_id=None, draft_id=None)
        self.allow_amounts(res.order.total_inr)
        return {"order_id": res.order.order_id, "created": res.created, "total_inr": str(res.order.total_inr),
                "item_count": res.order.item_count, "inventory_basis": res.order.inventory_basis.value,
                "intelligence_refresh": "done" if res.refresh else ("failed: " + res.refresh_error
                                                                    if res.refresh_error else "skipped"),
                "next": "Tell the retailer the order number and total; the distributor confirms delivery."}

    # ------------------------------------------------------------------ exceptions
    def _callback(self, a: CallbackArgs) -> dict:
        cb = exc_svc.create_callback(self.s, self.clock, retailer_id=self.call.retailer_id, call_id=self.call.call_id,
                                     requested_text=a.requested_time_text, reason=a.reason, actor=self.actor)
        parsed = exc_svc.parse_callback_time(a.requested_time_text, self.clock.now)
        self.move(S.CALLBACK_REQUESTED, "callback scheduled")
        self.put(callback_id=cb.id)
        return {"callback_id": cb.id, "scheduled_for": cb.scheduled_for.astimezone(self.clock.now.tzinfo).isoformat(),
                "interpretation": parsed.interpretation,
                "next": "Confirm the time back to the retailer, thank them and close."}

    def _complaint(self, a: ComplaintArgs) -> dict:
        c = exc_svc.create_complaint(self.s, self.clock, retailer_id=self.call.retailer_id, call_id=self.call.call_id,
                                     category=a.category, description=a.description,
                                     related_order_ref=a.related_order_ref, actor=self.actor)
        self.move(S.COMPLAINT_RECORDED, f"complaint {a.category}")
        return {"complaint_id": c.id, "category": c.category.value,
                "next": "Apologise, say the team will follow up, and ask if they still want to order today."}

    def _escalation(self, a: EscalationArgs) -> dict:
        e = exc_svc.create_escalation(self.s, self.clock, retailer_id=self.call.retailer_id, call_id=self.call.call_id,
                                      reason=a.reason, details=a.details, actor=self.actor)
        blocking = a.reason in set(self.cfg.get("nba.blocking_escalation_reasons", []) or [])
        if blocking:
            self.move(S.ESCALATION_REQUESTED, f"escalation {a.reason}")
        return {"escalation_id": e.id, "reason": e.reason.value, "stops_selling": blocking,
                "next": ("Tell the retailer the sales team will call them, then close." if blocking else
                         "Say you cannot offer any extra discount but have passed the request on; prices stay at "
                         "billing price. The call can continue.")}

    def _insight(self, a: InsightArgs) -> dict:
        m = exc_svc.record_insight(self.s, self.clock, retailer_id=self.call.retailer_id, call_id=self.call.call_id,
                                   insight_type=a.insight_type, text=a.text, actor=self.actor)
        return {"insight_id": m.id, "insight_type": m.insight_type.value}

    def _feedback_once(self, sku_id: str, kind: str, outcome: str, note: str | None) -> RecommendationFeedback:
        existing = self.s.scalars(select(RecommendationFeedback).where(
            RecommendationFeedback.call_id == self.call.call_id, RecommendationFeedback.sku_id == sku_id,
            RecommendationFeedback.kind == kind, RecommendationFeedback.outcome == outcome)).first()
        if existing is not None:
            return existing
        return exc_svc.record_feedback(self.s, self.clock, retailer_id=self.call.retailer_id,
                                       call_id=self.call.call_id, sku_id=sku_id, kind=kind, outcome=outcome,
                                       note=note, actor=self.actor)

    def _feedback(self, a: FeedbackArgs) -> dict:
        f = self._feedback_once(a.sku_id, a.kind, a.outcome, a.note)
        if a.kind == "CROSS_SELL":
            self.put(cross_sell_done=True, cross_sell_declined=a.outcome == "DECLINED" or
                     bool(self.sd.get("cross_sell_declined")))
        return {"feedback_id": f.id, "kind": f.kind.value, "outcome": f.outcome.value,
                "note": "A declined cross-sell is not offered again on this call or for 30 days."
                if a.kind == "CROSS_SELL" and a.outcome == "DECLINED" else None}

    def _preference(self, a: PreferenceArgs) -> dict:
        old = (self.retailer.preferences.preferred_language if a.field == "preferred_language"
               else self.retailer.preferences.calling_window_text) if self.retailer.preferences else None
        u = exc_svc.record_preference_update(self.s, retailer_id=self.call.retailer_id, call_id=self.call.call_id,
                                             field=a.field, new_value=a.new_value, old_value=old, actor=self.actor)
        return {"update_id": u.id, "field": u.field, "new_value": u.new_value,
                "note": "Recorded as a request; source preferences are not edited."}

    def _not_interested(self, a: NotInterestedArgs) -> dict:
        sm.transition(self.s, self.call, S.DECLINED, "retailer not interested")
        audit(self.s, actor=self.actor, action="CALL_DECLINED", entity_type="call", entity_id=self.call.call_id,
              call_id=self.call.call_id, payload={"note": a.note})
        return {"declined": True, "next": "Thank them, do not push. Optionally ask once if another time suits."}

    def _dnc(self, a: DncArgs) -> dict:
        exc_svc.request_dnc(self.s, retailer_id=self.call.retailer_id, call_id=self.call.call_id,
                            source=DncSource.RETAILER_REQUEST, reason=a.reason, actor=self.actor)
        sm.transition(self.s, self.call, S.DNC_REQUESTED, "retailer asked not to be called")
        self.put(pending_completion="DNC")
        return {"dnc": True, "next": "Acknowledge, apologise for the disturbance and close. No selling."}

    def _complete(self, a: CompleteArgs) -> dict:
        self.put(pending_completion=a.outcome)
        return {"will_end_after_reply": True, "outcome_hint": a.outcome}


# --------------------------------------------------------------------------- helpers
_ID_DENY = ("wrong number", "galat number", "rong number", "not this", "no one", "nobody", "koi nahi",
            "yahan koi", "you have the wrong", "this is not", "not the shop", "not the store", "nahi hai yeh",
            "dukaan nahi", "dukan nahi", "who is this", "kaun bol", "don't know", "pata nahi", "is not here")
_ID_AFFIRM = ("speaking", "bol raha", "bol rahi", "yes", "haan", "han ji", "ha ji", "ji haan", "ji bolo",
              "boliye", "bolo", "this is", "main hi", "mein hi", "owner", "yahi hai", "right", "correct", "ji")


def identity_lexicon(text: str, store_name: str) -> str:
    """Deterministic read of the answer to "Am I speaking with <store>?": CONFIRMED, DENIED or UNCLEAR."""
    t = normalise_text(text)
    if not t:
        return "UNCLEAR"
    padded = f" {t} "
    if any(f" {w} " in padded for w in _ID_DENY):
        return "DENIED"
    name_tokens = [w for w in normalise_text(store_name).split() if len(w) > 3 and w not in
                   ("store", "stores", "general", "traders", "kirana", "provisions", "mart", "shop")]
    explicit = _any(STRONG, t) or _any(WEAK, t) or any(f" {w} " in padded for w in _ID_AFFIRM)
    negate = _any(NEGATE, t)
    if negate:
        # "nahi, yeh Balaji Mart nahi hai": the store name inside a negation is a denial, not a yes
        return "UNCLEAR" if explicit else "DENIED"
    if explicit or any(f" {w} " in padded for w in name_tokens):
        return "CONFIRMED"
    return "UNCLEAR"


def _jsonable(v):
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, Decimal):
        return str(v)
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def blocking_reasons(cfg: IntelligenceConfig) -> set[str]:
    return set(cfg.get("nba.blocking_escalation_reasons", []) or []) or {
        EscalationReason.HUMAN_REQUESTED.value, EscalationReason.COMPLAINT.value}
