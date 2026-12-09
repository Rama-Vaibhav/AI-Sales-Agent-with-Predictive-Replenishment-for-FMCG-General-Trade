"""Conversation engine interface. An engine reads the retailer's words, calls tools through the gateway and
returns one reply. Engines never touch the database directly."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

from app.db.models import CallSession

from ..guards import GuardContext, GuardResult, run_guards
from ..state_machine import VERIFIED_STATES
from ..tools import Gateway

INTENTS = ["IDENTITY_CONFIRMED", "WRONG_PERSON", "BUSY_CALLBACK", "ORDERING", "PRODUCT_QUESTION",
           "CONFIRMING_ORDER", "CORRECTION", "STOCK_SUFFICIENT", "NOT_INTERESTED", "COMPLAINT", "HUMAN_REQUEST",
           "DISCOUNT_REQUEST", "DO_NOT_CALL", "LANGUAGE_SWITCH", "SMALL_TALK", "UNCLEAR", "CALL_START"]


@dataclass
class TurnInput:
    call: CallSession
    gateway: Gateway
    retailer_text: str | None  # None on the opening turn
    retailer_language: str  # detected for this message (or the call language on the opening turn)
    stt_confidence: float | None = None
    event: str | None = None  # "CALL_ANSWERED" for the opening turn


@dataclass
class TurnResult:
    say: str
    language: str
    english_gloss: str
    retailer_intent: str | None = None
    retailer_english_gloss: str | None = None
    used_template: bool = False
    guard_trips: list[dict] = field(default_factory=list)
    failed: bool = False  # the engine could not produce a reply (timeout, error, refusal)
    failure_reason: str | None = None
    usage: dict | None = None
    rounds: int = 0


class ConversationProvider(Protocol):
    name: str

    def run_turn(self, inp: TurnInput) -> TurnResult: ...


def guard_context(gw: Gateway) -> GuardContext:
    call = gw.call
    verified = call.verified_at is not None and call.state in {s.value for s in VERIFIED_STATES}
    return GuardContext(verified=verified or call.verified_at is not None,
                        store_name=gw.retailer.name,
                        allowed_amounts={Decimal(a) for a in (call.session_data or {}).get("allowed_amounts", [])},
                        summary=gw.turn.summary)


def check_reply(gw: Gateway, text: str) -> GuardResult:
    r = run_guards(text, guard_context(gw))
    declined = (gw.call.session_data or {}).get("cross_sell_declined")
    cross = ((gw.call.context_snapshot or {}).get("cross_sell_candidate") or {})
    if declined and cross.get("product") and cross["product"].lower() in text.lower():
        r.add("CROSS_SELL_REPEAT", "The retailer already declined this cross-sell; do not offer it again.")
    return r
