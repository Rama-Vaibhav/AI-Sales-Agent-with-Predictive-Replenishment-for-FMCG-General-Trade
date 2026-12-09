"""Gemini engine tests with a scripted fake client (no network). Responses are real SDK objects
(GenerateContentResponse), so parts, function calls and thought signatures are replayed as the API would see them.
These check what this codebase controls; the model's own judgement is covered by `pytest -m llm` with a key."""
from __future__ import annotations

import copy
import itertools
from collections import deque
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from google.genai import errors, types
from sqlalchemy import select

from app.conversation.providers.common import SYSTEM_PROMPT
from app.conversation.providers.gemini import GeminiProvider
from app.conversation.state_machine import SALES_TOOLS
from app.conversation.templates import render
from app.db.models import AuditLog, CallbackTask, Order
from app.main import create_app
from tests.conftest import greeting_for, make_settings

CLOCK = "2026-11-20T12:30:00"
_ids = itertools.count(1)
SIG = "c2lnLWdlbWluaQ=="  # base64 thought signature, as the API returns it


class FakeGemini:
    def __init__(self):
        self.steps: deque = deque()
        self.requests: list[dict] = []
        self.models = SimpleNamespace(generate_content=self._generate)

    def queue(self, *steps):
        self.steps.extend(steps)

    def _generate(self, *, model, contents, config):
        self.requests.append({"model": model, "contents": [c.model_dump(mode="json", exclude_none=True) for c in contents],
                              "config": config})
        if not self.steps:
            raise AssertionError("unscripted model call")
        step = self.steps.popleft()
        out = step(self.requests[-1]) if callable(step) else step
        if isinstance(out, BaseException):
            raise out
        return out


def resp(*calls, text: str | None = None, finish: str = "STOP"):
    parts = []
    for i, (name, args, cid) in enumerate(calls):
        part = {"function_call": {"id": cid or f"call_{next(_ids)}", "name": name, "args": args}}
        if i == 0:
            part["thought_signature"] = SIG
        parts.append(part)
    if text is not None:
        parts.append({"text": text})
    cand = {"finish_reason": finish}
    if parts:
        cand["content"] = {"role": "model", "parts": parts}
    return types.GenerateContentResponse.model_validate({
        "candidates": [cand], "usage_metadata": {"prompt_token_count": 900, "candidates_token_count": 40,
                                                 "thoughts_token_count": 60}})


def call(name, args=None, cid=None):
    return (name, args or {}, cid)


def reply(say, intent="SMALL_TALK", cid=None):
    return call("reply_to_retailer", {"say": say, "language": "en", "english_gloss": say,
                                      "retailer_english_gloss": None, "retailer_intent": intent}, cid)


def last_responses(req) -> dict[str, dict]:
    user = [c for c in req["contents"] if c["role"] == "user"][-1]
    return {p["function_response"]["id"]: p["function_response"] for p in user["parts"] if "function_response" in p}


@pytest.fixture(scope="module")
def gem_app(tmp_path_factory):
    settings = make_settings(tmp_path_factory.mktemp("gemini"), auto_ingest_on_startup=True,
                             gemini_api_key="test-placeholder-not-a-key", llm_provider="gemini",
                             business_clock_mode="fixed", business_clock_fixed_datetime=CLOCK)
    app = create_app(settings)
    fake = FakeGemini()
    app.state.orchestrator.providers["gemini"] = GeminiProvider(settings, client=fake)
    with TestClient(app) as client:
        yield app, client, fake


@pytest.fixture
def env(gem_app, monkeypatch):
    app, client, fake = gem_app
    fake.steps.clear()
    fake.requests.clear()
    monkeypatch.setattr("app.conversation.providers.gemini.time.sleep", lambda _s: None)
    yield app, client, fake
    assert not fake.steps, "scripted steps left unused"


OPENING = "Hello, this is Marico's AI sales assistant. Am I speaking with the shop owner?"
VERIFY = "haan ji, main hi bol raha hoon"


def start(client, fake, rid):
    fake.queue(resp(reply(greeting_for(client, rid), "CALL_START", cid=f"open_{rid}")))
    r = client.post("/api/calls", json={"retailer_id": rid})
    assert r.status_code == 201, r.text
    return r.json()


def say(client, cid, text):
    r = client.post(f"/api/calls/{cid}/message", json={"text": text})
    assert r.status_code == 200, r.text
    return r.json()


def verify(client, fake, cid):
    fake.queue(resp(call("verify_retailer_identity", {"answer": "CONFIRMED", "evidence_quote": VERIFY})),
               resp(reply("Thank you. Do you have two minutes for this week's order?", "IDENTITY_CONFIRMED")))
    v = say(client, cid, VERIFY)
    assert v["state"] == "GREETING"
    return v


def agent(v):
    return [m for m in v["messages"] if m["role"] == "agent"][-1]["text"]


def tool_msgs(v, name):
    return [m for m in v["messages"] if m["role"] == "tool" and m["tool_name"] == name]


# --------------------------------------------------------------------------- tests
def test_request_shape_state_scoped_tools_and_replay(env):
    app, client, fake = env
    v = start(client, fake, "R068")
    assert v["mode_badge"] == "AI MODE (Gemini)" and agent(v) == greeting_for(client, "R068")
    cfg = fake.requests[0]["config"]
    assert cfg.system_instruction == SYSTEM_PROMPT
    fcc = cfg.tool_config.function_calling_config
    assert fcc.mode.value == "ANY"
    # before verification the model can only verify, take a callback/escalation/DNC, reply or end: no data tools
    assert not set(fcc.allowed_function_names) & SALES_TOOLS
    assert "reply_to_retailer" in fcc.allowed_function_names
    assert cfg.automatic_function_calling.disable is True and cfg.thinking_config.thinking_level.value == "LOW"
    params = {d.name: d.parameters_json_schema for d in cfg.tools[0].function_declarations}
    assert not [n for n, p in params.items() if {"retailer_id", "phone", "contact"} & set(p.get("properties", {}))]

    verify(client, fake, v["call_id"])
    turn2, round2 = fake.requests[1], fake.requests[2]
    model_turn = turn2["contents"][1]
    assert model_turn["role"] == "model" and model_turn["parts"][0]["thought_signature"] == SIG  # replayed intact
    user = turn2["contents"][-1]
    assert user["parts"][0]["function_response"] == {"id": "open_R068", "name": "reply_to_retailer",
                                                     "response": {"result": "delivered"}}
    assert VERIFY in user["parts"][1]["text"] and "<turn_state>" in user["parts"][2]["text"]
    res = next(iter(last_responses(round2).values()))["response"]
    assert res["ok"] is True and res["call_state"] == "GREETING"
    # after verification the sales tools open up
    assert "search_products" in round2["config"].tool_config.function_calling_config.allowed_function_names


def test_unrequested_product_is_refused(env):
    app, client, fake = env
    v = start(client, fake, "R033")
    verify(client, fake, v["call_id"])
    fake.queue(resp(call("add_order_item", {"sku_id": "P007", "quantity_expression": "6 packs",
                                            "source": "REPLENISHMENT_SUGGESTION"}, "add1")),
               lambda req: (_ := last_responses(req)["add1"]["response"]) and resp(reply(
                   "Before I add anything: how is your stock of Saffola Gold?", "ORDERING")))
    v = say(client, v["call_id"], "haan")  # a yes to "do you have two minutes?" is not an order
    res = tool_msgs(v, "add_order_item")[-1]["tool_result"]
    assert res["ok"] is False and res["error"] == "NOT_REQUESTED_BY_RETAILER"
    assert not any(d["lines"] for d in v["drafts"])


def test_reply_with_other_tools_is_not_sent(env):
    app, client, fake = env
    v = start(client, fake, "R024")
    verify(client, fake, v["call_id"])
    fake.queue(resp(call("search_products", {"query": "Saffola Gold 1 litre"}, "s1"), reply("Done!", cid="r1")))

    def after(req):
        r = last_responses(req)
        assert r["s1"]["response"]["ok"] is True and r["r1"]["response"]["error"] == "NOT_SENT"
        return resp(reply("How many pieces of Saffola Gold 1 litre would you like?", "ORDERING"))

    fake.queue(after)
    v = say(client, v["call_id"], "Saffola Gold 1 litre chahiye")
    assert agent(v) == "How many pieces of Saffola Gold 1 litre would you like?"


def test_guard_regenerates_once_then_safe_template(env):
    app, client, fake = env
    v = start(client, fake, "R014")
    leak = "Your usual Parachute Coconut Oil 200 ml order of 8 pieces is due."
    fake.queue(resp(reply(leak, cid="l1")),
               lambda req: last_responses(req)["l1"]["response"]["error"] == "NOT_SENT" and resp(reply(leak)))
    v = say(client, v["call_id"], "kaun bol raha hai?")
    assert "Parachute" not in agent(v) and v["state"] == "RETAILER_VERIFICATION"
    with app.state.session_factory() as s:
        trips = list(s.scalars(select(AuditLog).where(AuditLog.call_id == v["call_id"],
                                                      AuditLog.action == "GUARD_TRIPPED")))
    assert trips and trips[0].payload["engine"] == "gemini"


def test_order_needs_read_back_and_explicit_yes(env):
    app, client, fake = env
    v = start(client, fake, "R057")
    cid = v["call_id"]
    verify(client, fake, cid)
    fake.queue(resp(call("add_order_item", {"sku_id": "P008", "quantity_expression": "6 piece",
                                            "source": "RETAILER_REQUEST"})),
               resp(reply("Added 6 pieces of Saffola Active 1 litre. Anything else?", "ORDERING")))
    say(client, cid, "Saffola Active 1 litre 6 piece bhej do")

    def read_back(req):
        out = next(iter(last_responses(req).values()))["response"]
        assert out["ok"] is True
        return resp(reply(out["canonical_text"], "ORDERING"))

    fake.queue(resp(call("get_order_summary")), read_back)
    v = say(client, cid, "bas itna hi")
    assert v["state"] == "AWAITING_CONFIRMATION"
    version = v["drafts"][-1]["version"]
    fake.queue(resp(call("confirm_order", {"summary_version": version, "affirmation_quote": "hmm theek hai",
                                           "retailer_reply_classification": "STRONG_AFFIRM"})),
               resp(reply("Just to be sure, shall I place this order? Yes or no?", "UNCLEAR")))
    v = say(client, cid, "hmm theek hai")
    assert tool_msgs(v, "confirm_order")[-1]["tool_result"]["error"] == "NOT_CONFIRMED" and not v["orders"]
    fake.queue(resp(call("get_order_summary")), read_back)
    say(client, cid, "kya order hai, phir se batao")
    fake.queue(resp(call("confirm_order", {"summary_version": version, "affirmation_quote": "haan, place kar do",
                                           "retailer_reply_classification": "STRONG_AFFIRM"})),
               resp(call("complete_call", {"outcome": "ORDER_PLACED"})),
               resp(reply("Your order is placed. Thank you!", "CONFIRMING_ORDER")))
    v = say(client, cid, "haan, place kar do")
    assert v["outcome"] == "ORDER_PLACED" and len(v["orders"]) == 1
    assert [(ln["sku_id"], ln["quantity_units"]) for ln in v["orders"][0]["lines"]] == [("P008", 6)]
    with app.state.session_factory() as s:
        assert len(list(s.scalars(select(Order).where(Order.call_id == cid)))) == 1


def test_overload_uses_fallback_model_once(env):
    app, client, fake = env
    v = start(client, fake, "R095")
    overloaded = errors.ServerError(503, {"error": {"code": 503, "message": "overloaded", "status": "UNAVAILABLE"}})
    fake.queue(overloaded, resp(reply("Sorry, could you say that again?", "UNCLEAR")))
    v = say(client, v["call_id"], "hello?")
    assert [r["model"] for r in fake.requests[-2:]] == ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
    assert agent(v) == "Sorry, could you say that again?"
    meta = [m for m in v["messages"] if m["role"] == "agent"][-1]["tool_result"]
    assert meta["usage"]["fallback_model"] == "gemini-3.1-flash-lite"


def test_overload_retries_fallback_then_main_model(env):
    app, client, fake = env
    v = start(client, fake, "R044")
    def busy():
        return errors.ServerError(503, {"error": {"code": 503, "message": "overloaded", "status": "UNAVAILABLE"}})

    fake.queue(busy(), busy(), resp(reply("Sorry, could you say that again?", "UNCLEAR")))
    v = say(client, v["call_id"], "hello?")
    assert [r["model"] for r in fake.requests[-3:]] == ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite",
                                                        "gemini-3.5-flash-lite"]
    assert agent(v) == "Sorry, could you say that again?"


def test_safety_block_then_outage_fails_call_and_books_callback(env):
    app, client, fake = env
    v = start(client, fake, "R081")
    cid = v["call_id"]
    fake.queue(resp(finish="SAFETY"))
    v = say(client, cid, "haan")
    assert agent(v) in {render("technical_retry", "en")[0], render("technical_retry", "hi-Latn")[0]}
    down = errors.ServerError(503, {"error": {"code": 503, "message": "overloaded", "status": "UNAVAILABLE"}})
    fake.queue(down, copy.copy(down), copy.copy(down))
    v = say(client, cid, "hello?")
    assert v["state"] == "CALL_FAILED"
    with app.state.session_factory() as s:
        assert list(s.scalars(select(CallbackTask).where(CallbackTask.call_id == cid)))


def test_rejected_history_is_rebuilt_once(env):
    app, client, fake = env
    v = start(client, fake, "R073")
    fake.queue(errors.ClientError(400, {"error": {"code": 400, "message": "invalid thought signature",
                                                  "status": "INVALID_ARGUMENT"}}))

    def plain(req):
        assert "history resumed" in req["contents"][0]["parts"][0]["text"]
        assert "thought_signature" not in str(req["contents"])
        return resp(call("verify_retailer_identity", {"answer": "CONFIRMED", "evidence_quote": VERIFY}))

    fake.queue(plain, resp(reply("Thank you. Do you have two minutes?", "IDENTITY_CONFIRMED")))
    assert say(client, v["call_id"], VERIFY)["state"] == "GREETING"


def test_reply_in_the_wrong_script_is_rewritten_once(env):
    """An Odia shop greeted in Marathi (seen live): the reply is not sent, the model rewrites it in Odia script."""
    app, client, fake = env
    marathi = "नमस्कार, मी Marico तर्फे बोलत आहे. मी श्री लक्ष्मी एजन्सीशी बोलत आहे का?"
    odia = "ନମସ୍କାର, ମୁଁ Marico ର AI sales assistant। ମୁଁ କଣ ଶ୍ରୀ ଲକ୍ଷ୍ମୀ ଏଜେନ୍ସି ସହିତ କଥା ହେଉଛି?"
    fake.queue(resp(reply(marathi, "CALL_START", cid="m1")),
               lambda req: last_responses(req)["m1"]["response"]["error"] == "WRONG_SCRIPT" and resp(reply(odia, "CALL_START")))
    v = client.post("/api/calls", json={"retailer_id": "R018"}).json()
    assert agent(v) == odia
