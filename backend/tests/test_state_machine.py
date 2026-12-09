"""The call state machine checked against a golden table, every (from, to) pair, plus the safety invariants.

The golden table is written out here on purpose, separately from app/conversation/state_machine.py: a change to
the transitions has to be made in both places, so it cannot slip in unnoticed.
"""
from __future__ import annotations

import itertools

import pytest

from app.conversation import state_machine as sm
from app.conversation.tools import TOOL_DEFS, TOOL_NAMES
from app.domain.enums import CallState as S

INTERRUPTS = {"CALLBACK_REQUESTED", "COMPLAINT_RECORDED", "ESCALATION_REQUESTED", "DECLINED", "DNC_REQUESTED",
              "CALL_COMPLETED", "CALL_FAILED"}

GOLDEN: dict[str, set[str]] = {
    "IDLE": {"CALL_INITIATED"},
    "CALL_INITIATED": {"RETAILER_IDENTIFICATION", "CALL_FAILED"},
    "RETAILER_IDENTIFICATION": {"RETAILER_VERIFICATION", "CALL_COMPLETED", "CALL_FAILED"},
    "RETAILER_VERIFICATION": {"GREETING", "CALLBACK_REQUESTED", "DNC_REQUESTED", "ESCALATION_REQUESTED",
                              "CALL_COMPLETED", "CALL_FAILED"},
    "GREETING": {"REQUIREMENT_DISCOVERY", "PRODUCT_IDENTIFICATION", "QUANTITY_CLARIFICATION", "ORDER_DRAFT"}
    | INTERRUPTS,
    "REQUIREMENT_DISCOVERY": {"PRODUCT_IDENTIFICATION", "QUANTITY_CLARIFICATION", "INVENTORY_VALIDATION",
                              "ORDER_DRAFT", "ORDER_REVIEW"} | INTERRUPTS,
    "PRODUCT_IDENTIFICATION": {"REQUIREMENT_DISCOVERY", "QUANTITY_CLARIFICATION", "INVENTORY_VALIDATION",
                               "ORDER_DRAFT", "ORDER_REVIEW"} | INTERRUPTS,
    "QUANTITY_CLARIFICATION": {"REQUIREMENT_DISCOVERY", "PRODUCT_IDENTIFICATION", "INVENTORY_VALIDATION",
                               "ORDER_DRAFT", "ORDER_REVIEW"} | INTERRUPTS,
    "INVENTORY_VALIDATION": {"REQUIREMENT_DISCOVERY", "QUANTITY_CLARIFICATION", "ORDER_DRAFT", "ORDER_REVIEW"}
    | INTERRUPTS,
    "ORDER_DRAFT": {"REQUIREMENT_DISCOVERY", "PRODUCT_IDENTIFICATION", "QUANTITY_CLARIFICATION",
                    "INVENTORY_VALIDATION", "ORDER_REVIEW"} | INTERRUPTS,
    "ORDER_REVIEW": {"REQUIREMENT_DISCOVERY", "PRODUCT_IDENTIFICATION", "QUANTITY_CLARIFICATION", "ORDER_DRAFT",
                     "AWAITING_CONFIRMATION"} | INTERRUPTS,
    "AWAITING_CONFIRMATION": {"ORDER_CONFIRMED", "ORDER_REVIEW"} | INTERRUPTS,
    "ORDER_CONFIRMED": {"REQUIREMENT_DISCOVERY"} | (INTERRUPTS - {"DECLINED"}),
    "COMPLAINT_RECORDED": {"REQUIREMENT_DISCOVERY"} | (INTERRUPTS - {"COMPLAINT_RECORDED"}),
    "DECLINED": {"CALLBACK_REQUESTED", "DNC_REQUESTED", "CALL_COMPLETED", "CALL_FAILED"},
    "CALLBACK_REQUESTED": {"DNC_REQUESTED", "CALL_COMPLETED", "CALL_FAILED"},
    "ESCALATION_REQUESTED": {"DNC_REQUESTED", "CALL_COMPLETED", "CALL_FAILED"},
    "DNC_REQUESTED": {"CALL_COMPLETED", "CALL_FAILED"},
    "CALL_COMPLETED": set(),
    "CALL_FAILED": set(),
}

PAIRS = list(itertools.product(list(S), list(S)))


def test_golden_table_covers_every_state():
    assert set(GOLDEN) == {s.value for s in S} == {s.value for s in sm.TRANSITIONS}


@pytest.mark.parametrize("a,b", PAIRS, ids=[f"{a.value}->{b.value}" for a, b in PAIRS])
def test_every_pair_matches_golden(a, b):
    assert sm.can_transition(a, b) == (b.value in GOLDEN[a.value])


def test_order_confirmed_only_from_awaiting_confirmation():  # G-CONFIRM
    assert [a for a in S if sm.can_transition(a, S.ORDER_CONFIRMED)] == [S.AWAITING_CONFIRMATION]


def test_awaiting_confirmation_only_from_order_review():  # G-REVIEW: a read-back always precedes the question
    assert [a for a in S if sm.can_transition(a, S.AWAITING_CONFIRMATION)] == [S.ORDER_REVIEW]


def test_edit_during_confirmation_returns_to_review():  # G-EDIT
    sales_targets = sm.TRANSITIONS[S.AWAITING_CONFIRMATION] - set(sm._INTERRUPTS)
    assert sales_targets == {S.ORDER_CONFIRMED, S.ORDER_REVIEW}


def test_terminal_states_have_no_exits():
    assert all(not sm.TRANSITIONS[t] for t in sm.TERMINAL)


def test_dnc_only_closes_the_call():  # G-DNC
    assert sm.TRANSITIONS[S.DNC_REQUESTED] == {S.CALL_COMPLETED, S.CALL_FAILED}


def test_no_sales_state_before_verification():  # G-VERIFY
    reachable_pre = set()
    for a in sm.PRE_VERIFICATION | {S.IDLE}:
        reachable_pre |= sm.TRANSITIONS[a]
    assert reachable_pre & sm.SALES_STATES == {S.GREETING}
    assert [a for a in S if sm.can_transition(a, S.GREETING)] == [S.RETAILER_VERIFICATION]


def test_every_state_can_end():
    for a in S:
        if a in sm.TERMINAL or a == S.IDLE:
            continue
        assert sm.can_transition(a, S.CALL_FAILED), a


# --------------------------------------------------------------------------- tool permissions
def test_tool_tables_agree():
    assert set(sm.TOOL_STATES) == set(TOOL_NAMES) == {t["name"] for t in TOOL_DEFS}
    assert sm.SALES_TOOLS <= set(TOOL_NAMES)


def test_no_data_tools_before_verification():
    for state in sm.PRE_VERIFICATION:
        allowed = set(sm.allowed_tools(state))
        assert not (allowed & sm.SALES_TOOLS), (state, allowed & sm.SALES_TOOLS)
    assert set(sm.allowed_tools(S.RETAILER_VERIFICATION)) == {
        "verify_retailer_identity", "create_callback", "create_escalation", "update_do_not_call", "complete_call"}


def test_confirm_order_only_while_awaiting_confirmation():
    assert sm.TOOL_STATES["confirm_order"] == {S.AWAITING_CONFIRMATION}


def test_nothing_sells_after_dnc_or_at_the_end():
    assert sm.allowed_tools(S.DNC_REQUESTED) == ["complete_call"]
    for t in sm.TERMINAL | {S.IDLE, S.CALL_INITIATED}:
        assert sm.allowed_tools(t) == []


def test_closing_states_offer_no_sales_tools():
    for state in sm.CLOSING_STATES:
        assert not set(sm.allowed_tools(state)) & sm.SALES_TOOLS, state


def test_tool_schemas_are_closed_and_never_take_a_retailer():
    for t in TOOL_DEFS:
        schema = t["input_schema"]
        assert schema["type"] == "object" and schema["additionalProperties"] is False, t["name"]
        assert not {"retailer_id", "phone", "contact_token", "distributor_id"} & set(schema["properties"]), t["name"]
