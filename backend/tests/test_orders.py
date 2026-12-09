"""Phase 5 integration: drafts, stock/MOQ checks, versioning, transactional idempotent confirmation, concurrency,
stock contention, learning loop, cancellation and exception -> NBA effects. Runs on its own ingested database."""
from __future__ import annotations

import threading
import uuid
from decimal import Decimal

import pytest

from app.core.clock import BusinessClock
from app.core.errors import InsufficientStock, ValidationFailed
from app.services import orders as svc
from tests.conftest import set_fixed_clock


@pytest.fixture(scope="module")
def app_client(fresh_app):
    app, client = fresh_app
    set_fixed_clock(client, "2026-11-20T12:30:00")
    return app, client


def _draft(client, rid):
    r = client.post("/api/orders/draft", json={"retailer_id": rid})
    assert r.status_code == 201, r.text
    return r.json()


def _atp(client, rid, sku):
    return client.get(f"/api/inventory/{rid}/{sku}").json()["atp_units"]


def _stocked(client, rid, qty, exclude=()):
    """A SKU the retailer's own distributor can supply `qty` of (chosen from live data, not hard-coded)."""
    dist = client.get(f"/api/retailers/{rid}").json()["distributor"]["distributor_id"]
    inv = client.get(f"/api/distributors/{dist}/inventory").json()
    return next(v["sku_id"] for v in sorted(inv, key=lambda v: -v["atp_units"])
                if v["atp_units"] >= qty and v["sku_id"] not in exclude)


def _confirm(client, draft_id, version, key=None, note="Retailer confirmed on a recorded line"):
    return client.post(f"/api/orders/{draft_id}/confirm", json={"summary_version": version, "operator_note": note},
                       headers={"Idempotency-Key": key or uuid.uuid4().hex})


def test_out_of_stock_line_is_refused_cs03(app_client):
    _, client = app_client
    d = _draft(client, "R059")  # D006 has 0 units of P001
    r = client.post(f"/api/orders/{d['id']}/items", json={"sku_id": "P001", "quantity_units": 2})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INSUFFICIENT_STOCK"
    assert r.json()["error"]["details"]["available_units"] == 0
    assert client.get(f"/api/orders/drafts/{d['id']}").json()["items"] == []


def test_more_than_stock_is_refused_not_reduced_cs13(app_client):
    _, client = app_client
    d = _draft(client, "R061")
    atp = _atp(client, "R061", "P013")
    r = client.post(f"/api/orders/{d['id']}/items", json={"sku_id": "P013", "quantity_units": atp + 5})
    assert r.status_code == 409 and r.json()["error"]["details"]["available_units"] == atp
    ok = client.post(f"/api/orders/{d['id']}/items", json={"sku_id": "P013", "quantity_units": atp})
    assert ok.status_code == 200 and ok.json()["items"][0]["quantity_units"] == atp


def test_boxes_need_clarification_and_create_no_line_cs07(app_client):
    _, client = app_client
    d = _draft(client, "R066")
    r = client.post(f"/api/orders/{d['id']}/items", json={"sku_id": "P007", "quantity_expression": "2 boxes"})
    assert r.status_code == 422 and r.json()["error"]["details"]["reason_code"] == "CASE_UNIT"
    assert client.get(f"/api/orders/drafts/{d['id']}").json()["items"] == []
    hist = client.get("/api/retailers/R066/history").json()["rows"]
    row = next(h for h in hist if _atp(client, "R066", h["sku_id"]) >= h["last_order_qty"])
    ok = client.post(f"/api/orders/{d['id']}/items", json={"sku_id": row["sku_id"], "quantity_expression": "same as last time"})
    item = ok.json()["items"][0]
    assert item["quantity_units"] == row["last_order_qty"]
    assert item["original_expression"] == "same as last time" and "same as last time" in item["unit_interpretation"]


def test_versioning_read_back_and_correction_cs04_cs17(app_client):
    _, client = app_client
    d = _draft(client, "R068")
    v = client.post(f"/api/orders/{d['id']}/items", json={"sku_id": "P007", "quantity_units": 10}).json()
    assert v["version"] == 2 and Decimal(v["items"][0]["unit_price_inr"]) == Decimal("820.00")
    s1 = client.post(f"/api/orders/{d['id']}/review").json()
    assert s1["ok"] and s1["version"] == 2 and "Shall I place this order?" in s1["canonical_text"]
    assert "10 5-litre packs of Saffola Gold 5 litre at ₹820.00 = ₹8,200.00" in s1["canonical_text"]
    item_id = v["items"][0]["id"]
    v3 = client.patch(f"/api/orders/{d['id']}/items/{item_id}", json={"quantity_units": 15}).json()
    assert v3["version"] == 3 and v3["status"] == "OPEN"  # any change returns to review
    stale = _confirm(client, d["id"], 2)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "STATE_CONFLICT"
    s2 = client.post(f"/api/orders/{d['id']}/review").json()
    assert s2["version"] == 3 and s2["total_inr"] == "12300.00"
    ok = _confirm(client, d["id"], 3)
    assert ok.status_code == 200, ok.text
    order = ok.json()["order"]
    assert order["lines"][0]["quantity_units"] == 15 and order["total_inr"] == "12300.00"
    assert order["draft_version"] == 3 and order["price_basis"].startswith("billing price")


def test_confirm_requires_summary_and_idempotency_key(app_client):
    _, client = app_client
    d = _draft(client, "R014")
    client.post(f"/api/orders/{d['id']}/items", json={"sku_id": _stocked(client, "R014", 2), "quantity_units": 2})
    no_key = client.post(f"/api/orders/{d['id']}/confirm", json={"summary_version": 2, "operator_note": "x"})
    assert no_key.status_code == 422
    not_reviewed = _confirm(client, d["id"], 2)
    assert not_reviewed.status_code == 409  # never confirmed without a read-back


def test_duplicate_confirmation_returns_same_order(app_client):
    _, client = app_client
    d = _draft(client, "R018")
    r = client.post(f"/api/orders/{d['id']}/items", json={"sku_id": _stocked(client, "R018", 3), "quantity_units": 3})
    assert r.status_code == 200, r.text
    client.post(f"/api/orders/{d['id']}/review")
    key = uuid.uuid4().hex
    a = _confirm(client, d["id"], 2, key=key).json()
    b = _confirm(client, d["id"], 2, key=key).json()  # network retry, same key
    c = _confirm(client, d["id"], 2).json()  # different key, same draft
    assert a["order"]["order_id"] == b["order"]["order_id"] == c["order"]["order_id"]
    assert a["created"] is True and c["created"] is False
    orders = client.get("/api/orders", params={"retailer_id": "R018"}).json()
    assert len(orders) == 1
    reused = _confirm(client, d["id"], 2, key=key, note="different body")
    assert reused.status_code == 409


def test_learning_loop_after_confirmation_case15(app_client):
    _, client = app_client
    before = client.get("/api/intelligence/replenishment/R022/P003").json()
    rid, sku = "R022", None
    preds = client.get("/api/intelligence/replenishment/R022").json()
    target = next(p for p in preds if p["timing_status"] in ("OVERDUE", "DUE_FOR_REORDER") and (p["atp_units"] or 0) >= 2)
    sku = target["sku_id"]
    atp_before = _atp(client, rid, sku)
    d = _draft(client, rid)
    client.post(f"/api/orders/{d['id']}/items", json={"sku_id": sku, "quantity_units": 2})
    client.post(f"/api/orders/{d['id']}/review")
    out = _confirm(client, d["id"], 2).json()
    assert out["intelligence_refresh_error"] is None
    assert _atp(client, rid, sku) == atp_before - 2  # ledger debit
    detail = client.get(f"/api/intelligence/replenishment/{rid}/{sku}").json()
    cur = detail["current"]
    assert cur["interval_method"] == "OBSERVED_BLENDED" and cur["n_observed_intervals"] == 1
    assert cur["timing_status"] == "NOT_DUE" and cur["days_since_last_order"] == 0
    assert any(h["id"] == target["id"] and not h["is_current"] for h in detail["history"])
    runs = client.get("/api/intelligence/runs", params={"limit": 2}).json()
    assert {r["trigger"] for r in runs} == {"ORDER_CONFIRMED"} and {r["scope"] for r in runs} == {rid}
    evals = client.get("/api/intelligence/evaluation").json()["outcome_checks"]
    assert any(r["retailer_id"] == rid and r["sku_id"] == sku for r in evals["rows"])
    assert before  # unrelated pair still readable


def test_cancel_reverses_stock_and_purchase_evidence(app_client):
    _, client = app_client
    d = _draft(client, "R023")
    sku = _stocked(client, "R023", 4)
    atp0 = _atp(client, "R023", sku)
    client.post(f"/api/orders/{d['id']}/items", json={"sku_id": sku, "quantity_units": 4})
    client.post(f"/api/orders/{d['id']}/review")
    oid = _confirm(client, d["id"], 2).json()["order"]["order_id"]
    assert _atp(client, "R023", sku) == atp0 - 4
    assert client.get(f"/api/intelligence/replenishment/R023/{sku}").json()["current"]["days_since_last_order"] == 0
    cancelled = client.post(f"/api/orders/{oid}/cancel", json={"reason": "retailer called back to cancel"}).json()
    assert cancelled["status"] == "CANCELLED" and _atp(client, "R023", sku) == atp0
    events = client.get("/api/retailers/R023/history").json()["events"]
    assert all(e["source"] != "PROTOTYPE_CONFIRMED_ORDER" for e in events)  # no longer purchase evidence


def test_concurrent_confirms_create_exactly_one_order(app_client):
    app, client = app_client
    d = _draft(client, "R024")
    client.post(f"/api/orders/{d['id']}/items", json={"sku_id": _stocked(client, "R024", 1), "quantity_units": 1})
    client.post(f"/api/orders/{d['id']}/review")
    results, errors = [], []
    with app.state.session_factory() as s:
        clock = BusinessClock(app.state.settings, s).state()

    def go():
        try:
            r = svc.confirm_order(app.state.engine, clock, app.state.intelligence_config, draft_id=d["id"],
                                  summary_version=2, confirmed_by="operator", operator_note="concurrency test",
                                  refresh_intelligence=False)
            results.append(r)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors, errors
    assert len({r.order.order_id for r in results}) == 1 and sum(r.created for r in results) == 1


def test_two_retailers_cannot_jointly_overcommit_stock(app_client):
    app, client = app_client
    atp = _atp(client, "R061", "P020")  # D007, shared with R066
    each = atp // 2 + 1
    drafts = []
    for rid in ("R062", "R063"):
        d = _draft(client, rid)
        r = client.post(f"/api/orders/{d['id']}/items", json={"sku_id": "P020", "quantity_units": each})
        assert r.status_code == 200, r.text  # each fits on its own
        client.post(f"/api/orders/{d['id']}/review")
        drafts.append(d["id"])
    with app.state.session_factory() as s:
        clock = BusinessClock(app.state.settings, s).state()
    outcomes = []

    def go(did):
        try:
            svc.confirm_order(app.state.engine, clock, app.state.intelligence_config, draft_id=did, summary_version=2,
                              confirmed_by="operator", operator_note="contention test", refresh_intelligence=False)
            outcomes.append("ok")
        except InsufficientStock:
            outcomes.append("stock")

    threads = [threading.Thread(target=go, args=(did,)) for did in drafts]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(outcomes) == ["ok", "stock"]
    assert _atp(client, "R061", "P020") == atp - each >= 0
    loser = [client.get(f"/api/orders/drafts/{did}").json() for did in drafts]
    assert {x["status"] for x in loser} == {"CONFIRMED", "OPEN"}  # loser is back to review, nothing reduced


def test_on_call_confirmation_needs_strong_quoted_affirmation(app_client):
    app, client = app_client
    with app.state.session_factory() as s:
        clock = BusinessClock(app.state.settings, s).state()
        cfg = app.state.intelligence_config
        d = svc.create_draft(s, retailer_id="R031", call_id=None)
        svc.add_item(s, clock, cfg, d, sku_id=_stocked(client, "R031", 1), qty=1)
        svc.build_summary(s, clock, cfg, d)
        s.commit()
        did, ver = d.id, d.version
    kw = dict(draft_id=did, summary_version=ver, confirmed_by="retailer_on_call", refresh_intelligence=False)
    for msg, quote in [("ok", "ok"), ("theek hai", "theek hai"), ("haan confirm kar do", "yes place it"),
                       ("haan but make it 3", "haan")]:
        with pytest.raises(ValidationFailed):
            svc.confirm_order(app.state.engine, clock, cfg, retailer_message=msg, affirmation_quote=quote, **kw)
    r = svc.confirm_order(app.state.engine, clock, cfg, retailer_message="Haan, confirm kar do",
                          affirmation_quote="confirm kar do", **kw)
    assert r.created and r.order.confirmation_quote == "confirm kar do"


def test_prices_are_billing_price_and_no_discount_field(app_client):
    _, client = app_client
    orders = client.get("/api/orders").json()
    assert orders
    for o in orders:
        assert not any("discount" in k for k in o) and all("discount" not in k for ln in o["lines"] for k in ln)
        for line in o["lines"]:
            p = next(x for x in client.get("/api/products").json() if x["sku_id"] == line["sku_id"])
            assert line["unit_price_inr"] == p["billing_price_inr"]


# --------------------------------------------------------------------------- exceptions -> NBA
def _nba(client, rid):
    return client.get(f"/api/intelligence/next-best-actions/{rid}").json()["current"]


def test_callback_schedules_nba_cs02(app_client):
    _, client = app_client
    r = client.post("/api/exceptions/callbacks", json={"retailer_id": "R033", "requested_text": "call after 5 PM"})
    from datetime import datetime
    assert r.status_code == 201
    assert datetime.fromisoformat(r.json()["scheduled_for"]) == datetime.fromisoformat("2026-11-20T17:00:00+05:30")
    n = _nba(client, "R033")
    assert n["action"] == "SCHEDULE_CALLBACK" and n["queue_section"] == "callbacks"


def test_unreadable_callback_time_is_rejected(app_client):
    _, client = app_client
    r = client.post("/api/exceptions/callbacks", json={"retailer_id": "R033", "requested_text": "later"})
    assert r.status_code == 422


def test_complaint_suppresses_sales_until_resolved_cs06(app_client):
    _, client = app_client
    c = client.post("/api/exceptions/complaints", json={"retailer_id": "R034", "category": "WRONG_QUANTITY",
                                                         "description": "Received 8 instead of 10"}).json()
    assert _nba(client, "R034")["action"] == "RESOLVE_COMPLAINT"
    client.patch(f"/api/exceptions/complaints/{c['id']}", json={"status": "RESOLVED", "note": "credit note issued"})
    assert _nba(client, "R034")["action"] in ("CALL_NOW", "SCHEDULE_CALL")


def test_human_escalation_blocks_but_discount_request_does_not(app_client):
    _, client = app_client
    client.post("/api/exceptions/escalations", json={"retailer_id": "R036", "reason": "DISCOUNT_REQUEST"})
    assert _nba(client, "R036")["action"] in ("CALL_NOW", "SCHEDULE_CALL")
    client.post("/api/exceptions/escalations", json={"retailer_id": "R036", "reason": "HUMAN_REQUESTED"})
    assert _nba(client, "R036")["action"] == "HUMAN_ESCALATION"


def test_dnc_lift_requires_operator_reason(app_client):
    _, client = app_client
    assert client.post("/api/exceptions/dnc/R001/clear", json={"reason": " "}).status_code == 422
    dnc = client.get("/api/exceptions/dnc").json()
    assert {e["retailer_id"] for e in dnc["effective"]} >= {"R001", "R025", "R082"}
