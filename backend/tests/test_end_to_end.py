"""The closed loop, end to end through the API, the way the console drives it:
call queue -> start the call from its action -> verify -> order by talking -> read-back -> yes -> order
-> stock debited -> prediction for that SKU refreshed -> next best action moves on -> analytics count it."""
from __future__ import annotations

from decimal import Decimal

import pytest

from tests.conftest import set_fixed_clock

CLOCK = "2026-11-20T12:30:00"


@pytest.fixture(scope="module")
def app_client(fresh_app):
    app, client = fresh_app
    set_fixed_clock(client, CLOCK)
    return app, client


def test_queue_to_order_to_refreshed_intelligence(app_client):
    app, client = app_client
    queue = client.get("/api/intelligence/next-best-actions", params={"section": "call_now"}).json()
    nba = next(n for n in queue if n["retailer_id"] == "R024")
    assert nba["action"] == "CALL_NOW" and nba["can_start_call"] is True
    sku, qty = "P014", 10  # Set Wet Hair Gel 250 g: D003 holds 100 units
    atp_before = client.get(f"/api/inventory/R024/{sku}").json()["atp_units"]
    pred_before = client.get(f"/api/intelligence/replenishment/R024/{sku}").json()["current"]

    call = client.post("/api/calls", json={"retailer_id": "R024", "nba_id": nba["id"]})
    assert call.status_code == 201, call.text
    cid = call.json()["call_id"]
    consumed = client.get("/api/intelligence/next-best-actions/R024").json()
    assert all(h["id"] != nba["id"] or h["status"] == "CONSUMED" for h in consumed["history"])

    def say(text):
        r = client.post(f"/api/calls/{cid}/message", json={"text": text})
        assert r.status_code == 200, r.text
        return r.json()

    say("haan ji, main hi bol raha hoon")
    say("haan")
    v = say(f"Set Wet Hair Gel {qty} piece chahiye")
    assert [(ln["sku_id"], ln["quantity_units"]) for ln in v["drafts"][-1]["lines"]] == [(sku, qty)]
    v = say("bas itna hi")
    if v["state"] != "AWAITING_CONFIRMATION":
        v = say("nahi")
    read_back = [m for m in v["messages"] if m["role"] == "agent"][-1]["text"]
    assert v["state"] == "AWAITING_CONFIRMATION" and f"{qty} pieces" in read_back and "1,000.00" in read_back
    v = say("haan, confirm kar do")
    assert v["state"] == "CALL_COMPLETED" and v["outcome"] == "ORDER_PLACED"
    order = v["orders"][0]
    assert order["confirmation_quote"] == "haan, confirm kar do" and order["price_basis"]

    # stock: the mapped distributor's ATP drops by exactly the ordered units
    assert client.get(f"/api/inventory/R024/{sku}").json()["atp_units"] == atp_before - qty
    # intelligence: the order is new purchase evidence; the pair is no longer due
    pred_after = client.get(f"/api/intelligence/replenishment/R024/{sku}").json()["current"]
    assert pred_after["id"] != pred_before["id"]
    assert pred_after["days_since_last_order"] == 0 and pred_after["timing_status"] == "NOT_DUE"
    events = client.get("/api/retailers/R024/history").json()["events"]
    assert any(e["source"] == "PROTOTYPE_CONFIRMED_ORDER" and e["sku_id"] == sku and e["quantity_units"] == qty
               for e in events)
    # the queue moves on: a connected call today means no second call now
    nba_after = client.get("/api/intelligence/next-best-actions/R024").json()["current"]
    assert nba_after["action"] != "CALL_NOW" and nba_after["can_start_call"] is False
    # analytics count it from the stored records
    tiles = {t["key"]: t for t in client.get("/api/analytics/overview").json()["tiles"]}
    assert tiles["orders"]["value"] == 1 and Decimal(tiles["order_value"]["value"]) == Decimal(order["total_inr"])
    # and the prediction made before the order is checked against what happened (not reported as accuracy)
    checks = client.get("/api/intelligence/evaluation").json()["outcome_checks"]
    assert any(r["retailer_id"] == "R024" and r["sku_id"] == sku for r in checks["rows"])
    assert "not accuracy" in checks["label"]
