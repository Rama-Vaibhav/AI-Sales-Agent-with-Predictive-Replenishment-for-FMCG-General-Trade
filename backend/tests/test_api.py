"""HTTP API contracts for Phase 2 endpoints."""
from decimal import Decimal

from fastapi import FastAPI
from fastapi.testclient import TestClient
from uvicorn.importer import import_from_string

from app import main as app_main
from tests.conftest import make_settings


def test_health_reports_db_ingestion_and_provider_fallbacks(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok" and body["snapshot_date"] == "2026-11-20"
    assert body["clock"]["business_date"] == "2026-11-20"
    llm = body["providers"]["llm"]
    assert llm["effective"] == "rule_based" and llm["fallback_reason"] and llm["key_present"] is False
    assert body["providers"]["telephony"]["mode"] == "simulated"


def test_responses_carry_correlation_id(client):
    r = client.get("/api/health", headers={"X-Correlation-ID": "abc123"})
    assert r.headers["X-Correlation-ID"] == "abc123"


def test_uvicorn_app_main_app_is_the_fastapi_app(tmp_path, monkeypatch):
    # A plain `import app.x` in main.py would resolve this to the package: uvicorn starts, then fails every request
    monkeypatch.setattr(app_main, "Settings", lambda: make_settings(tmp_path))
    loaded = import_from_string("app.main:app")
    assert isinstance(loaded, FastAPI)
    with TestClient(loaded) as client:
        assert client.get("/api/health").status_code == 200


def test_retailer_list_and_filters(client):
    assert len(client.get("/api/retailers").json()) == 100
    dnc = client.get("/api/retailers", params={"dnc": True}).json()
    assert sorted(r["retailer_id"] for r in dnc) == ["R001", "R025", "R082"]
    d7 = client.get("/api/retailers", params={"distributor_id": "D007"}).json()
    assert len(d7) == 10 and all(r["distributor_id"] == "D007" for r in d7)
    assert {r["retailer_id"] for r in client.get("/api/retailers", params={"q": "sharma"}).json()} >= {"R001", "R059", "R068"}


def test_retailer_detail(client):
    r = client.get("/api/retailers/R068").json()
    assert r["name"] == "Sharma Kirana Store" and r["distributor"]["distributor_id"] == "D007"
    assert r["preferences"]["calling_window"] == "12:00-14:00"
    assert r["preferences"]["preferred_brands"] == ["Set Wet", "Livon", "Parachute"]
    assert Decimal(r["preferences"]["typical_order_value_inr"]) == Decimal("4167")
    assert r["dnc"]["is_dnc"] is False
    dnc = client.get("/api/retailers/R001").json()["dnc"]
    assert dnc["is_dnc"] is True and dnc["source"] == "WORKBOOK"


def test_unknown_retailer_is_404_with_error_envelope(client):
    r = client.get("/api/retailers/R999")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "NOT_FOUND" and r.json()["error"]["correlation_id"]


def test_history_days_since_recomputed_from_business_date(client):
    h = client.get("/api/retailers/R068/history").json()
    assert h["business_date"] == "2026-11-20" and len(h["rows"]) == 10 and len(h["events"]) == 10
    p7 = next(r for r in h["rows"] if r["sku_id"] == "P007")
    assert (p7["last_order_qty"], p7["previous_order_qty"], p7["avg_monthly_qty"]) == (9, 10, 8)
    assert all(r["days_since_last_order"] == r["days_since_last_order_source"] for r in h["rows"])
    client.put("/api/system/clock", json={"mode": "fixed", "fixed_datetime": "2026-11-30T12:00:00"})
    later = client.get("/api/retailers/R068/history").json()
    assert all(r["days_since_last_order"] == r["days_since_last_order_source"] + 10 for r in later["rows"])


def test_products_and_search_flag_ambiguity(client):
    assert len(client.get("/api/products").json()) == 20
    res = client.get("/api/products/search", params={"q": "Parachute 200 ml"}).json()
    top = [c["product"]["sku_id"] for c in res["candidates"] if c["score"] == res["candidates"][0]["score"]]
    assert res["ambiguous"] is True and sorted(top) == ["P002", "P004", "P005"]
    gold5 = client.get("/api/products/search", params={"q": "saffola gold 5L"}).json()
    assert gold5["ambiguous"] is False and gold5["candidates"][0]["product"]["sku_id"] == "P007"


def test_inventory_endpoint_uses_retailer_distributor(client):
    r = client.get("/api/inventory/R059/P001").json()
    assert r["distributor_id"] == "D006" and r["atp_units"] == 0 and r["stock_status"] == "Out of stock"
    r = client.get("/api/inventory/R068/P007").json()
    assert r["distributor_id"] == "D007" and r["atp_units"] == 70 and r["freshness"] == "FRESH"
    assert client.get("/api/inventory/R068/P999").status_code == 404


def test_inventory_becomes_stale_when_clock_moves_to_today(client):
    client.put("/api/system/clock", json={"mode": "fixed", "fixed_datetime": "2026-12-09T12:00:00"})
    r = client.get("/api/inventory/R068/P007").json()
    assert r["freshness"] == "STALE" and r["is_fresh"] is False and "not live stock" in r["disclosure"]


def test_distributors_summary(client):
    rows = client.get("/api/distributors").json()
    assert len(rows) == 10 and sum(r["retailer_count"] for r in rows) == 100
    d5 = next(r for r in rows if r["distributor_id"] == "D005")
    assert d5["out_of_stock_skus"] == 4  # P006, P007, P010, P015
    assert len(client.get("/api/distributors/D005/inventory").json()) == 20


def test_data_quality_endpoint(client):
    body = client.get("/api/system/data-quality").json()
    assert body["run"]["status"] == "SUCCESS" and body["run"]["error_count"] == 0
    assert body["issues"][0]["severity"] == "WARN"  # sorted: errors, warnings, info
    warns = client.get("/api/system/data-quality", params={"severity": "warn"}).json()["issues"]
    assert warns and all(i["severity"] == "WARN" for i in warns)


def test_ingest_endpoint_is_idempotent(client):
    body = client.post("/api/system/ingest").json()
    assert body["skipped"] is True
