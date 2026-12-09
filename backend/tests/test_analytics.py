"""Analytics are computed from stored records: zero prototype activity at first, then exactly what one call did."""
from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.db.models import Order, Retailer
from app.services.dnc import effective_dnc_map
from tests.conftest import set_fixed_clock


@pytest.fixture(scope="module")
def app_client(fresh_app):
    app, client = fresh_app
    set_fixed_clock(client, "2026-11-20T12:30:00")
    return app, client


def tiles(client) -> dict:
    out = client.get("/api/analytics/overview").json()
    return {t["key"]: t for t in out["tiles"]}


def test_overview_before_any_call(app_client):
    app, client = app_client
    t = tiles(client)
    with app.state.session_factory() as s:
        assert t["retailers"]["value"] == s.scalar(select(func.count()).select_from(Retailer)) == 100
        assert t["dnc_retailers"]["value"] == sum(x.is_dnc for x in effective_dnc_map(s).values())
    assert t["retailers"]["source"] == "workbook data" and t["calls_attempted"]["source"] == "prototype activity"
    summary = client.get("/api/intelligence/next-best-actions/summary").json()
    assert t["call_now"]["value"] == summary["sections"]["call_now"] > 0
    repl = client.get("/api/intelligence/replenishment/summary").json()
    assert Decimal(t["opportunity_value"]["value"]) == Decimal(repl["fulfillable_value_inr"])
    for k in ("calls_attempted", "calls_verified", "orders", "callbacks_pending", "complaints_open"):
        assert t[k]["value"] == 0, k
    assert t["conversion"]["value"] is None and t["aov"]["value"] is None  # no data yet, not zero
    assert all(x["definition"] for x in t.values())


def test_figures_follow_one_call(app_client):
    app, client = app_client
    cid = client.post("/api/calls", json={"retailer_id": "R024"}).json()["call_id"]
    for text in ("haan ji, main hi bol raha hoon", "haan", "Set Wet Hair Gel 10 piece chahiye", "bas itna hi"):
        v = client.post(f"/api/calls/{cid}/message", json={"text": text}).json()
    if v["state"] != "AWAITING_CONFIRMATION":
        v = client.post(f"/api/calls/{cid}/message", json={"text": "nahi"}).json()
    v = client.post(f"/api/calls/{cid}/message", json={"text": "haan, confirm kar do"}).json()
    assert len(v["orders"]) == 1
    order = v["orders"][0]

    t = tiles(client)
    assert (t["calls_attempted"]["value"], t["calls_answered"]["value"], t["calls_verified"]["value"],
            t["calls_completed"]["value"], t["orders"]["value"]) == (1, 1, 1, 1, 1)
    assert t["conversion"]["value"] == 1.0
    assert Decimal(t["order_value"]["value"]) == Decimal(order["total_inr"]) == Decimal(t["aov"]["value"])

    f = client.get("/api/analytics/funnel").json()
    counts = [s["count"] for s in f["stages"]]
    assert counts == [1, 1, 1, 1, 1, 1]
    assert f["outcomes"] == {"ORDER_PLACED": 1} and f["engines"] == {"rule_based": 1}

    d = {r["distributor_id"]: r for r in client.get("/api/analytics/distributors").json()["distributors"]}
    assert d["D003"]["reserved_units"] == 10 and d["D003"]["confirmed_orders"] == 1
    assert Decimal(d["D003"]["order_value_inr"]) == Decimal(order["total_inr"])
    assert all(r["reserved_units"] == 0 for k, r in d.items() if k != "D003")
    assert sum(r["retailers"] for r in d.values()) == 100

    rec = client.get("/api/analytics/recommendations").json()
    assert rec["confirmed_order_lines"] == 1
    assert [(x["source"], x["units"]) for x in rec["order_lines_by_source"]] == [("RETAILER_REQUEST", 10)]
    kinds = {x["kind"]: x for x in rec["feedback"]}
    assert kinds["CROSS_SELL"]["DECLINED"] >= 1 and kinds["CROSS_SELL"]["acceptance_rate"] == 0.0
    with app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Order)) == 1
