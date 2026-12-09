"""Call state machine (docs/04 §4.1). The transition table and the tool permissions live here and nowhere else.

A transition not listed in TRANSITIONS is illegal and raises StateConflict. Staying in the same state is not a
transition (nothing is recorded). Tests check every (from, to) pair against a golden table.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.errors import StateConflict
from app.db.models import CallSession, CallStateTransition
from app.domain.enums import Actor, CallState

S = CallState

TERMINAL = frozenset({S.CALL_COMPLETED, S.CALL_FAILED})
PRE_VERIFICATION = frozenset({S.CALL_INITIATED, S.RETAILER_IDENTIFICATION, S.RETAILER_VERIFICATION})
# connected and verified states where the conversation can still go anywhere (interrupts are allowed)
SALES_STATES = frozenset({S.GREETING, S.REQUIREMENT_DISCOVERY, S.PRODUCT_IDENTIFICATION, S.QUANTITY_CLARIFICATION,
                          S.INVENTORY_VALIDATION, S.ORDER_DRAFT, S.ORDER_REVIEW, S.AWAITING_CONFIRMATION})
ORDER_EDIT_STATES = frozenset({S.REQUIREMENT_DISCOVERY, S.PRODUCT_IDENTIFICATION, S.QUANTITY_CLARIFICATION,
                               S.INVENTORY_VALIDATION, S.ORDER_DRAFT, S.ORDER_REVIEW, S.AWAITING_CONFIRMATION})
# after these the agent only closes politely (or, for some, schedules a callback first)
CLOSING_STATES = frozenset({S.CALLBACK_REQUESTED, S.ESCALATION_REQUESTED, S.DECLINED, S.DNC_REQUESTED})
VERIFIED_STATES = SALES_STATES | CLOSING_STATES | {S.ORDER_CONFIRMED, S.COMPLAINT_RECORDED}

# interrupts available from every verified, still-selling state
_INTERRUPTS = {S.CALLBACK_REQUESTED, S.COMPLAINT_RECORDED, S.ESCALATION_REQUESTED, S.DECLINED, S.DNC_REQUESTED,
               S.CALL_COMPLETED, S.CALL_FAILED}

TRANSITIONS: dict[CallState, frozenset[CallState]] = {
    S.IDLE: frozenset({S.CALL_INITIATED}),
    S.CALL_INITIATED: frozenset({S.RETAILER_IDENTIFICATION, S.CALL_FAILED}),
    S.RETAILER_IDENTIFICATION: frozenset({S.RETAILER_VERIFICATION, S.CALL_COMPLETED, S.CALL_FAILED}),
    # before verification: busy -> callback, wrong person -> end; an opt-out and a request for a human (e.g. in a
    # language the agent cannot serve) are always honoured. None of these discloses retailer data.
    S.RETAILER_VERIFICATION: frozenset({S.GREETING, S.CALLBACK_REQUESTED, S.DNC_REQUESTED, S.ESCALATION_REQUESTED,
                                        S.CALL_COMPLETED, S.CALL_FAILED}),
    S.GREETING: frozenset({S.REQUIREMENT_DISCOVERY, S.PRODUCT_IDENTIFICATION, S.QUANTITY_CLARIFICATION,
                           S.ORDER_DRAFT} | _INTERRUPTS),
    S.REQUIREMENT_DISCOVERY: frozenset({S.PRODUCT_IDENTIFICATION, S.QUANTITY_CLARIFICATION, S.INVENTORY_VALIDATION,
                                        S.ORDER_DRAFT, S.ORDER_REVIEW} | _INTERRUPTS),
    S.PRODUCT_IDENTIFICATION: frozenset({S.REQUIREMENT_DISCOVERY, S.QUANTITY_CLARIFICATION, S.INVENTORY_VALIDATION,
                                         S.ORDER_DRAFT, S.ORDER_REVIEW} | _INTERRUPTS),
    S.QUANTITY_CLARIFICATION: frozenset({S.REQUIREMENT_DISCOVERY, S.PRODUCT_IDENTIFICATION, S.INVENTORY_VALIDATION,
                                         S.ORDER_DRAFT, S.ORDER_REVIEW} | _INTERRUPTS),
    S.INVENTORY_VALIDATION: frozenset({S.REQUIREMENT_DISCOVERY, S.QUANTITY_CLARIFICATION, S.ORDER_DRAFT,
                                       S.ORDER_REVIEW} | _INTERRUPTS),
    S.ORDER_DRAFT: frozenset({S.REQUIREMENT_DISCOVERY, S.PRODUCT_IDENTIFICATION, S.QUANTITY_CLARIFICATION,
                              S.INVENTORY_VALIDATION, S.ORDER_REVIEW} | _INTERRUPTS),
    S.ORDER_REVIEW: frozenset({S.REQUIREMENT_DISCOVERY, S.PRODUCT_IDENTIFICATION, S.QUANTITY_CLARIFICATION,
                               S.ORDER_DRAFT, S.AWAITING_CONFIRMATION} | _INTERRUPTS),
    # G-CONFIRM: ORDER_CONFIRMED only from here. G-EDIT: any change goes back to ORDER_REVIEW
    S.AWAITING_CONFIRMATION: frozenset({S.ORDER_CONFIRMED, S.ORDER_REVIEW} | _INTERRUPTS),
    S.ORDER_CONFIRMED: frozenset({S.REQUIREMENT_DISCOVERY} | _INTERRUPTS - {S.DECLINED}),
    S.COMPLAINT_RECORDED: frozenset({S.REQUIREMENT_DISCOVERY} | _INTERRUPTS - {S.COMPLAINT_RECORDED}),
    # a refusal can turn into an agreed callback (surprise case); otherwise the call closes
    S.DECLINED: frozenset({S.CALLBACK_REQUESTED, S.DNC_REQUESTED, S.CALL_COMPLETED, S.CALL_FAILED}),
    S.CALLBACK_REQUESTED: frozenset({S.DNC_REQUESTED, S.CALL_COMPLETED, S.CALL_FAILED}),
    # G-DNC / human handover: the AI stops selling
    S.ESCALATION_REQUESTED: frozenset({S.DNC_REQUESTED, S.CALL_COMPLETED, S.CALL_FAILED}),
    S.DNC_REQUESTED: frozenset({S.CALL_COMPLETED, S.CALL_FAILED}),
    S.CALL_COMPLETED: frozenset(),
    S.CALL_FAILED: frozenset(),
}

# --------------------------------------------------------------------------- tool permissions
_DATA = VERIFIED_STATES - {S.DNC_REQUESTED}
_EXCEPTION_STATES = (SALES_STATES | {S.ORDER_CONFIRMED, S.COMPLAINT_RECORDED, S.DECLINED, S.CALLBACK_REQUESTED})
TOOL_STATES: dict[str, frozenset[CallState]] = {
    "verify_retailer_identity": frozenset({S.RETAILER_VERIFICATION}),
    "get_retailer_profile": frozenset(SALES_STATES | {S.ORDER_CONFIRMED, S.COMPLAINT_RECORDED}),
    "get_purchase_history": frozenset(SALES_STATES | {S.ORDER_CONFIRMED, S.COMPLAINT_RECORDED}),
    "get_replenishment_predictions": frozenset(SALES_STATES | {S.ORDER_CONFIRMED, S.COMPLAINT_RECORDED}),
    "get_next_best_action": frozenset(SALES_STATES | {S.ORDER_CONFIRMED, S.COMPLAINT_RECORDED}),
    "get_recommendations": frozenset(SALES_STATES | {S.ORDER_CONFIRMED, S.COMPLAINT_RECORDED}),
    "search_products": frozenset(SALES_STATES | {S.ORDER_CONFIRMED, S.COMPLAINT_RECORDED}),
    "get_product_catalog": frozenset(SALES_STATES | {S.ORDER_CONFIRMED, S.COMPLAINT_RECORDED}),
    "get_inventory": frozenset(SALES_STATES | {S.ORDER_CONFIRMED, S.COMPLAINT_RECORDED}),
    "calculate_order_price": frozenset(SALES_STATES | {S.ORDER_CONFIRMED, S.COMPLAINT_RECORDED}),
    "create_order_draft": frozenset(ORDER_EDIT_STATES | {S.GREETING, S.ORDER_CONFIRMED, S.COMPLAINT_RECORDED}),
    "add_order_item": frozenset(ORDER_EDIT_STATES | {S.GREETING, S.ORDER_CONFIRMED, S.COMPLAINT_RECORDED}),
    "update_order_item": ORDER_EDIT_STATES,
    "remove_order_item": ORDER_EDIT_STATES,
    "validate_order": ORDER_EDIT_STATES,
    "get_order_summary": ORDER_EDIT_STATES,
    "confirm_order": frozenset({S.AWAITING_CONFIRMATION}),
    "create_callback": frozenset(_EXCEPTION_STATES | {S.RETAILER_VERIFICATION}),
    "create_complaint": frozenset(_EXCEPTION_STATES - {S.DECLINED, S.CALLBACK_REQUESTED}),
    "create_escalation": frozenset(_EXCEPTION_STATES | {S.RETAILER_VERIFICATION}),
    "record_market_insight": frozenset(_EXCEPTION_STATES),
    "record_recommendation_feedback": frozenset(_EXCEPTION_STATES),
    "request_preference_update": frozenset(_EXCEPTION_STATES),
    "record_not_interested": frozenset(SALES_STATES | {S.COMPLAINT_RECORDED}),
    "update_do_not_call": frozenset(_DATA | {S.RETAILER_VERIFICATION} - {S.DNC_REQUESTED}),
    "complete_call": frozenset(set(CallState) - TERMINAL - {S.IDLE, S.CALL_INITIATED}),
}
SALES_TOOLS = frozenset({"get_retailer_profile", "get_purchase_history", "get_replenishment_predictions",
                         "get_next_best_action", "get_recommendations", "search_products", "get_product_catalog",
                         "get_inventory", "calculate_order_price", "create_order_draft", "add_order_item",
                         "update_order_item", "remove_order_item", "validate_order", "get_order_summary",
                         "confirm_order"})


def can_transition(a: CallState, b: CallState) -> bool:
    return b in TRANSITIONS.get(a, frozenset())


def allowed_tools(state: CallState) -> list[str]:
    return sorted(name for name, states in TOOL_STATES.items() if state in states)


def tool_allowed(name: str, state: CallState) -> bool:
    return state in TOOL_STATES.get(name, frozenset())


def transition(session: Session, call: CallSession, to: CallState, trigger: str,
               actor: Actor = Actor.SYSTEM) -> bool:
    """Move the call to `to`. Returns False when it is already there; raises StateConflict if illegal."""
    current = CallState(call.state)
    if current == to:
        return False
    if not can_transition(current, to):
        raise StateConflict(f"Illegal call transition {current.value} -> {to.value}",
                            details={"from": current.value, "to": to.value, "trigger": trigger})
    call.state = to
    session.add(CallStateTransition(call_id=call.call_id, from_state=current.value, to_state=to.value,
                                    trigger=trigger[:120]))
    audit(session, actor=actor, action="CALL_STATE", entity_type="call", entity_id=call.call_id,
          call_id=call.call_id, payload={"from": current.value, "to": to.value, "trigger": trigger})
    return True


def path_to(session: Session, call: CallSession, targets: list[CallState], trigger: str) -> None:
    """Walk through intermediate states (e.g. ORDER_REVIEW then AWAITING_CONFIRMATION), each one recorded."""
    for t in targets:
        transition(session, call, t, trigger)
