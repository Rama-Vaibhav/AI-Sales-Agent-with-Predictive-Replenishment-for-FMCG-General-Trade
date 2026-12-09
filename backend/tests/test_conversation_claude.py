"""Claude engine tests with a scripted fake client (no network, no key). They check what this codebase controls:
the request shape, the tool loop, transcript continuity, guards, the confirmation gates and failure handling.
They do not test Claude's own judgement; that needs a live key (see test_llm_live.py, marker `llm`).

Responses are real SDK objects (BetaMessage), so content blocks are replayed exactly as the API would return them.
"""
from __future__ import annotations

import copy
import itertools
import json
from collections import deque
from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from anthropic.types.beta import BetaMessage
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.conversation.providers.claude import FALLBACK_BETA, STRICT_LIMITS, ClaudeProvider, build_tool_list
from app.conversation.templates import render
from app.db.models import AuditLog, CallbackTask, Order
from app.main import create_app
from tests.conftest import greeting_for, make_settings

CLOCK = "2026-11-20T12:30:00"
_ids = itertools.count(1)


# --------------------------------------------------------------------------- fake API
class FakeClient:
    """Stands in for anthropic.Anthropic: each create() pops the next scripted step (a message, an exception, or a
    callable that inspects the request and returns one of those)."""

    def __init__(self):
        self.steps: deque = deque()
        self.requests: list[dict] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def queue(self, *steps) -> None:
        self.steps.extend(steps)

    def _create(self, **kw):
        self.requests.append(copy.deepcopy(kw))
        if not self.steps:
            raise AssertionError("the engine made a model call the test did not script")
        step = self.steps.popleft()
        out = step(kw) if callable(step) else step
        if isinstance(out, BaseException):
            raise out
        return out


def msg(*blocks, stop: str = "tool_use", iterations: list | None = None) -> BetaMessage:
    usage = {"input_tokens": 120, "output_tokens": 30, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    if iterations is not None:
        usage["iterations"] = iterations
    return BetaMessage.model_validate({
        "id": f"msg_{next(_ids)}", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
        "content": list(blocks), "stop_reason": stop, "stop_sequence": None, "usage": usage})


def think() -> dict:
    return {"type": "thinking", "thinking": "Working out the next step.", "signature": "c2lnLTEyMw=="}


def use(name: str, args: dict, id: str | None = None) -> dict:
    return {"type": "tool_use", "id": id or f"toolu_{next(_ids)}", "name": name, "input": args}


def reply(say: str, *, intent: str = "SMALL_TALK", lang: str = "en", id: str | None = None) -> dict:
    return use("reply_to_retailer", {"say": say, "language": lang, "english_gloss": say,
                                     "retailer_english_gloss": None, "retailer_intent": intent}, id)


def last_results(kw: dict) -> dict[str, dict]:
    """tool_use_id -> tool_result block, from the newest user message of a request."""
    user = [m for m in kw["messages"] if m["role"] == "user"][-1]
    return {b["tool_use_id"]: b for b in user["content"] if isinstance(b, dict) and b.get("type") == "tool_result"}


# --------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def claude_app(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("claude")
    # a placeholder key only makes the server choose the Claude engine; the fake client replaces the real one
    settings = make_settings(tmp, auto_ingest_on_startup=True, anthropic_api_key="test-placeholder-not-a-key",
                             business_clock_mode="fixed", business_clock_fixed_datetime=CLOCK)
    app = create_app(settings)
    fake = FakeClient()
    app.state.orchestrator.providers["anthropic"] = ClaudeProvider(settings, client=fake)
    with TestClient(app) as client:
        assert app.state.startup_ingestion_error is None
        yield app, client, fake


@pytest.fixture
def env(claude_app):
    app, client, fake = claude_app
    fake.steps.clear()
    fake.requests.clear()
    yield app, client, fake
    assert not fake.steps, "scripted model steps were left unused"


OPENING = "Hello, this is Marico's AI sales assistant. Am I speaking with the shop owner?"
VERIFY = "haan ji, main hi bol raha hoon"


def start(client, fake, rid: str) -> dict:
    fake.queue(msg(think(), reply(greeting_for(client, rid), intent="CALL_START", id=f"toolu_open_{rid}")))
    r = client.post("/api/calls", json={"retailer_id": rid})
    assert r.status_code == 201, r.text
    return r.json()


def say(client, cid: str, text: str) -> dict:
    r = client.post(f"/api/calls/{cid}/message", json={"text": text})
    assert r.status_code == 200, r.text
    return r.json()


def verify(client, fake, cid: str) -> dict:
    fake.queue(msg(think(), use("verify_retailer_identity", {"answer": "CONFIRMED", "evidence_quote": VERIFY})),
               msg(reply("Thank you. Do you have two minutes for this week's order?", intent="IDENTITY_CONFIRMED")))
    v = say(client, cid, VERIFY)
    assert v["state"] == "GREETING"
    return v


def agent(v: dict) -> str:
    return [m for m in v["messages"] if m["role"] == "agent"][-1]["text"]


def tool_msgs(v: dict, name: str) -> list[dict]:
    return [m for m in v["messages"] if m["role"] == "tool" and m["tool_name"] == name]


def audits(app, call_id: str, action: str) -> list[AuditLog]:
    with app.state.session_factory() as s:
        return list(s.scalars(select(AuditLog).where(AuditLog.call_id == call_id, AuditLog.action == action)))


# --------------------------------------------------------------------------- tests
def test_request_shape_and_tool_loop(env):
    app, client, fake = env
    v = start(client, fake, "R068")
    assert v["mode_badge"] == "AI MODE (Claude)" and v["llm_provider"] == "anthropic"
    assert v["state"] == "RETAILER_IDENTIFICATION" and agent(v) == greeting_for(client, "R068")

    req = fake.requests[0]
    assert req["model"] == "claude-opus-5-5"
    assert req["tool_choice"] == {"type": "auto"}
    assert req["output_config"] == {"effort": "low"}
    assert req["fallbacks"] == "default" and FALLBACK_BETA in req["betas"]
    assert req["system"][0]["cache_control"] == {"type": "ephemeral"} and req["cache_control"] == {"type": "ephemeral"}
    assert "thinking" not in req  # always on for this model; the field is not sent
    assert all(t["input_schema"]["additionalProperties"] is False for t in req["tools"])
    strict = {t["name"] for t in req["tools"] if t.get("strict")}
    assert len(strict) <= STRICT_LIMITS["tools"]  # above the compile limit every request would be a 400
    assert {"reply_to_retailer", "verify_retailer_identity", "add_order_item", "update_order_item",
            "confirm_order", "update_do_not_call", "create_escalation", "complete_call"} <= strict
    # the server binds the retailer; no tool lets the model name one
    assert not [t["name"] for t in req["tools"] if {"retailer_id", "phone", "contact"} & set(t["input_schema"]["properties"])]
    assert req["messages"][-1]["role"] == "system" and "<turn_state>" in req["messages"][-1]["content"]
    assert '"identity_verified": false' in req["messages"][-1]["content"]
    assert "<call_event>" in req["messages"][0]["content"][-1]["text"]

    v = verify(client, fake, v["call_id"])
    assert tool_msgs(v, "verify_retailer_identity")[-1]["tool_result"]["ok"] is True
    turn2, round2 = fake.requests[1], fake.requests[2]
    # the transcript is replayed verbatim, thinking signature included
    assert [m["role"] for m in turn2["messages"]] == ["user", "system", "assistant", "user", "system"]
    assert turn2["messages"][2]["content"][0] == think()
    # the opening reply's tool call is closed at the start of the next user message
    user = turn2["messages"][-2]
    assert user["content"][0] == {"type": "tool_result", "tool_use_id": "toolu_open_R068", "content": "delivered"}
    assert f">{VERIFY}</retailer_said>" in user["content"][1]["text"]
    # round 2 carries the gateway's result for the verification call
    res = json.loads(next(iter(last_results(round2).values()))["content"])
    assert res["ok"] is True and res["call_state"] == "GREETING"


def test_guard_regenerates_once_then_uses_safe_template(env):
    app, client, fake = env
    v = start(client, fake, "R033")
    leak = "Your usual Parachute Coconut Oil 200 ml order of 8 pieces is due this week."
    fake.queue(msg(reply(leak, id="toolu_leak1")))

    def second_try(kw):
        res = last_results(kw)["toolu_leak1"]
        assert res["is_error"] is True and res["content"].startswith("Not sent.")
        return msg(reply(leak))

    fake.queue(second_try)
    v = say(client, v["call_id"], "kaun bol raha hai?")  # before verification: nothing may be disclosed
    assert "Parachute" not in agent(v) and "8" not in agent(v)
    assert v["state"] == "RETAILER_VERIFICATION"
    trips = audits(app, v["call_id"], "GUARD_TRIPPED")
    assert len(trips) >= 2 and all(t.payload["engine"] == "anthropic" for t in trips[:2])
    assert {t["guard"] for t in trips[0].payload["trips"]} == {"DISCLOSURE"}


def test_reply_together_with_other_tools_is_not_sent(env):
    app, client, fake = env
    v = start(client, fake, "R024")
    verify(client, fake, v["call_id"])
    fake.queue(msg(use("search_products", {"query": "Saffola Gold 1 litre"}, id="toolu_s"),
                   reply("Done, I've added it.", id="toolu_r1")))
    ask = "How many pieces of Saffola Gold 1 litre would you like?"

    def after(kw):
        res = last_results(kw)
        assert not res["toolu_s"].get("is_error") and json.loads(res["toolu_s"]["content"])["ok"] is True
        assert res["toolu_r1"]["is_error"] is True and "Not sent" in res["toolu_r1"]["content"]
        return msg(reply(ask, intent="ORDERING"))

    fake.queue(after)
    v = say(client, v["call_id"], "Saffola Gold 1 litre chahiye")
    assert agent(v) == ask
    assert not any(d["lines"] for d in v["drafts"])


def test_tool_outside_its_state_is_rejected_and_audited(env):
    app, client, fake = env
    v = start(client, fake, "R014")
    verify(client, fake, v["call_id"])
    fake.queue(msg(use("confirm_order", {"summary_version": 1, "affirmation_quote": "haan, order confirm kar do",
                                         "retailer_reply_classification": "STRONG_AFFIRM"})),
               msg(reply("Sure. Which products would you like this week?", intent="ORDERING")))
    v = say(client, v["call_id"], "haan, order confirm kar do")
    res = tool_msgs(v, "confirm_order")[-1]["tool_result"]
    assert res["ok"] is False and res["error"] == "TOOL_NOT_ALLOWED_IN_STATE"
    assert not v["orders"]
    assert audits(app, v["call_id"], "TOOL_REJECTED")


def test_order_needs_read_back_and_explicit_yes(env):
    """G-REVIEW and G-CONFIRM in AI mode: a weak "theek hai" is vetoed even if the model calls it a yes, a confirm
    without a fresh read-back is refused, and the order that is placed is exactly the version read back."""
    app, client, fake = env
    v = start(client, fake, "R057")
    cid = v["call_id"]
    verify(client, fake, cid)

    fake.queue(msg(use("add_order_item", {"sku_id": "P008", "quantity_expression": "6 piece",
                                          "source": "RETAILER_REQUEST"})),
               msg(reply("Added 6 pieces of Saffola Active 1 litre. Anything else?", intent="ORDERING")))
    v = say(client, cid, "Saffola Active 1 litre 6 piece bhej do")
    assert [(ln["sku_id"], ln["quantity_units"]) for ln in v["drafts"][-1]["lines"]] == [("P008", 6)]

    def read_back(kw):
        out = json.loads(next(iter(last_results(kw).values()))["content"])
        assert out["ok"] is True and out["call_state"] == "AWAITING_CONFIRMATION"
        return msg(reply(out["canonical_text"], intent="ORDERING"))

    fake.queue(msg(use("get_order_summary", {})), read_back)
    v = say(client, cid, "bas itna hi")
    assert v["state"] == "AWAITING_CONFIRMATION" and "6" in agent(v)
    version = v["drafts"][-1]["version"]

    # "theek hai" is not a yes, whatever the model says
    fake.queue(msg(use("confirm_order", {"summary_version": version, "affirmation_quote": "hmm theek hai",
                                         "retailer_reply_classification": "STRONG_AFFIRM"})),
               msg(reply("Just to be sure, shall I place this order? Please say yes or no.", intent="UNCLEAR")))
    v = say(client, cid, "hmm theek hai")
    assert tool_msgs(v, "confirm_order")[-1]["tool_result"]["error"] == "NOT_CONFIRMED"
    assert not v["orders"] and v["state"] == "AWAITING_CONFIRMATION"

    # the read-back is no longer the last thing said: a confirm now is refused until it is read again
    fake.queue(msg(use("confirm_order", {"summary_version": version, "affirmation_quote": "haan, place kar do",
                                         "retailer_reply_classification": "STRONG_AFFIRM"})),
               msg(use("get_order_summary", {})), read_back)
    v = say(client, cid, "haan, place kar do")
    assert tool_msgs(v, "confirm_order")[-1]["tool_result"]["error"] == "STATE_CONFLICT"
    assert not v["orders"]

    def placed(kw):
        out = json.loads(next(iter(last_results(kw).values()))["content"])
        assert out["ok"] is True
        return msg(use("complete_call", {"outcome": "ORDER_PLACED"}))

    fake.queue(msg(use("confirm_order", {"summary_version": version, "affirmation_quote": "haan, place kar do",
                                         "retailer_reply_classification": "STRONG_AFFIRM"})),
               placed,
               msg(reply("Your order is placed. The distributor will confirm the delivery schedule. Thank you!",
                         intent="CONFIRMING_ORDER")))
    v = say(client, cid, "haan, place kar do")
    assert v["state"] == "CALL_COMPLETED" and v["outcome"] == "ORDER_PLACED"
    assert len(v["orders"]) == 1
    order = v["orders"][0]
    assert [(ln["sku_id"], ln["quantity_units"]) for ln in order["lines"]] == [("P008", 6)]
    assert order["draft_version"] == version
    with app.state.session_factory() as s:
        assert len(list(s.scalars(select(Order).where(Order.call_id == cid)))) == 1


def test_refusal_then_timeout_fails_the_call_and_books_a_callback(env):
    app, client, fake = env
    v = start(client, fake, "R095")
    cid = v["call_id"]
    fake.queue(msg(stop="refusal"))
    v = say(client, cid, "haan")
    assert agent(v) in {render("technical_retry", "en")[0], render("technical_retry", "hi-Latn")[0]}
    assert v["state"] == "RETAILER_VERIFICATION"
    fake.queue(anthropic.APITimeoutError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")))
    v = say(client, cid, "hello?")
    assert v["state"] == "CALL_FAILED" and v["ended"]
    assert agent(v) in {render("technical_failure", "en")[0], render("technical_failure", "hi-Latn")[0]}
    with app.state.session_factory() as s:
        assert list(s.scalars(select(CallbackTask).where(CallbackTask.call_id == cid)))


def test_rejected_history_is_rebuilt_once(env):
    app, client, fake = env
    v = start(client, fake, "R073")
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    fake.queue(anthropic.BadRequestError("messages: invalid thinking signature",
                                         response=httpx2.Response(400, request=req), body=None))

    def on_plain_history(kw):
        msgs = kw["messages"]
        assert "history resumed" in msgs[0]["content"]
        assert "thinking" not in json.dumps(msgs)
        user = msgs[-2]["content"]
        assert all(b.get("type") != "tool_result" for b in user)  # no dangling reference to the old transcript
        return msg(use("verify_retailer_identity", {"answer": "CONFIRMED", "evidence_quote": VERIFY}))

    fake.queue(on_plain_history, msg(reply("Thank you. Do you have two minutes?", intent="IDENTITY_CONFIRMED")))
    v = say(client, v["call_id"], VERIFY)
    assert v["state"] == "GREETING"


def test_schema_compile_error_drops_strict_mode_and_carries_on(env):
    app, client, fake = env
    provider = app.state.orchestrator.providers["anthropic"]
    v = start(client, fake, "R086")
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    fake.queue(anthropic.BadRequestError("Schema is too complex for compilation.",
                                         response=httpx2.Response(400, request=req), body=None))

    def without_strict(kw):
        assert not any(t.get("strict") for t in kw["tools"])
        return msg(use("verify_retailer_identity", {"answer": "CONFIRMED", "evidence_quote": VERIFY}))

    fake.queue(without_strict, msg(reply("Thank you. Do you have two minutes?", intent="IDENTITY_CONFIRMED")))
    try:
        v = say(client, v["call_id"], VERIFY)
        assert v["state"] == "GREETING" and provider.strict_enabled is False
    finally:
        provider.strict_enabled, provider.tools = True, build_tool_list(strict=True)


def test_strict_tool_list_fits_the_compile_limits():
    tools = build_tool_list(strict=True)
    assert len(tools) == 27 and len([t for t in tools if t.get("strict")]) <= STRICT_LIMITS["tools"]
    assert not any(t.get("strict") for t in build_tool_list(strict=False))


def test_text_only_answer_is_accepted_and_still_guarded(env):
    app, client, fake = env
    v = start(client, fake, "R081")
    fake.queue(msg({"type": "text", "text": "Sorry, could you say that again? Am I speaking with the shop owner?"},
                   stop="end_turn"))
    v = say(client, v["call_id"], "kya?")
    assert agent(v).startswith("Sorry, could you say that again?")


def test_fallback_usage_is_detected():
    usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0,
             "fallback": False}
    resp = msg(reply("ok"), iterations=[{"type": "fallback_message", "input_tokens": 5, "output_tokens": 2,
                                         "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0,
                                         "model": "claude-opus-5-5"}])
    ClaudeProvider._add_usage(usage, resp)
    assert usage["fallback"] is True and usage["input_tokens"] == 120
