"""Phase 3: predictive replenishment engine, persistence, evaluation and APIs.

Pure-engine tests use test-only fixtures (never loaded into the demo database). Integration tests
use the real ingested workbook at the snapshot business date 2026-11-20.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

import pytest

from app.config import PROJECT_ROOT, load_intelligence_config
from app.domain.enums import ConfidenceLevel, IntervalMethod, ReplenishmentStatus, TimingStatus
from app.intelligence import evaluation as ev
from app.intelligence.replenishment import (
    PairInput,
    consumption_prior,
    merge_same_day,
    predict_pair,
    round_half_up,
    suggest_quantity,
    timing_status,
)

CFG = load_intelligence_config(PROJECT_ROOT / "config" / "intelligence.yaml")
D = date(2026, 11, 20)


def pair(events, prev=None, avg=None, freq=30, atp=100, moq=1, fresh=True, price="100.00") -> PairInput:
    """Test-only fixture pair (labelled FIXTURE, never written to the demo DB)."""
    return PairInput(retailer_id="FIXTURE", sku_id="PX", distributor_id="DX", product_label="Fixture Oil 1 litre",
                     selling_unit="piece", moq_units=moq, billing_price=Decimal(price), events=tuple(events),
                     prev_qty_undated=prev, avg_monthly_qty=avg, retailer_frequency_days=freq, atp_units=atp,
                     stock_status="Available", inventory_fresh=fresh, inventory_snapshot_date=D, inventory_age_days=0)


# --------------------------------------------------------------------------- unit: building blocks
def test_round_half_up_is_not_bankers_rounding():
    assert [round_half_up(x) for x in (Fraction(45, 2), Fraction(5, 2), Fraction(135, 4), 2.4)] == [23, 3, 34, 2]


def test_consumption_prior_and_clamps():
    assert consumption_prior(9, 8, CFG) == (Fraction(135, 4), False)  # 9 / (8/30) = 33.75
    assert consumption_prior(1, 30, CFG) == (Fraction(7), True)  # 1 day -> clamped up to 7
    assert consumption_prior(100, 10, CFG) == (Fraction(60), True)  # 300 days -> clamped to 60
    assert consumption_prior(5, 0, CFG) == (None, False)


@pytest.mark.parametrize("d,expected", [
    (8, TimingStatus.NOT_DUE), (7, TimingStatus.APPROACHING_REORDER), (1, TimingStatus.APPROACHING_REORDER),
    (0, TimingStatus.DUE_FOR_REORDER), (-3, TimingStatus.DUE_FOR_REORDER), (-4, TimingStatus.OVERDUE)])
def test_status_thresholds(d, expected):
    assert timing_status(d, CFG) == expected


def test_quantity_median_moq_and_atp_cap():
    q = suggest_quantity([4, 3], avg_monthly=4, moq=1, atp=100, cfg=CFG)
    assert (q["suggested"], q["fulfillable"]) == (4, 4)  # median 3.5 -> half-up 4
    q = suggest_quantity([2, 9, 10, 11], avg_monthly=10, moq=1, atp=100, cfg=CFG)
    assert q["recent"] == [9, 10, 11] and q["suggested"] == 10  # only the last 3 orders count
    q = suggest_quantity([4], avg_monthly=4, moq=6, atp=100, cfg=CFG)
    assert q["suggested"] == 6 and "rounded up to MOQ multiple of 6" in q["flags"]
    q = suggest_quantity([10, 10], avg_monthly=10, moq=4, atp=10, cfg=CFG)
    assert (q["suggested"], q["fulfillable"]) == (12, 8)  # fulfillable rounded DOWN to a whole MOQ multiple
    q = suggest_quantity([30, 30], avg_monthly=10, moq=1, atp=100, cfg=CFG)
    assert q["implausible"] is True


def test_same_day_purchases_are_one_occasion():
    assert merge_same_day([(date(2026, 1, 2), 3), (date(2026, 1, 1), 1), (date(2026, 1, 2), 2)]) == [
        (date(2026, 1, 1), 1), (date(2026, 1, 2), 5)]


# --------------------------------------------------------------------------- brief §19 cases (fixtures)
def test_case1_sufficient_regular_history_can_reach_high():
    start = D - timedelta(days=95)
    events = [(start + timedelta(days=30 * i), 10) for i in range(4)]  # gaps 30, 30, 30
    r = predict_pair(pair(events, prev=10, avg=10), D, CFG)
    assert r.interval_method == IntervalMethod.OBSERVED_BLENDED and r.n_observed_intervals == 3
    assert r.interval_days == 30 and r.factors["confidence"]["evidence"] == 40
    assert r.confidence_level == ConfidenceLevel.HIGH and r.confidence_score >= 80


def test_case2_single_purchase_is_capped_below_high():
    r = predict_pair(pair([(D - timedelta(days=10), 10)], prev=10, avg=10), D, CFG)
    assert r.interval_method == IntervalMethod.CONSUMPTION_IMPLIED
    assert r.confidence_score == 80 and r.confidence_level == ConfidenceLevel.MEDIUM  # 80 points, still not HIGH


def test_case3_irregular_intervals_do_not_get_top_evidence_or_high():
    start = D - timedelta(days=80)
    events = [(start, 10), (start + timedelta(days=10), 10), (start + timedelta(days=50), 10),
              (start + timedelta(days=75), 10)]  # gaps 10, 40, 25: CV > 0.35
    r = predict_pair(pair(events, prev=10, avg=10), D, CFG)
    assert r.factors["interval"]["cv"] > 0.35
    assert r.factors["confidence"]["evidence"] == 30
    assert r.confidence_level != ConfidenceLevel.HIGH


def test_case4_and_13_no_history_is_insufficient_data():
    r = predict_pair(pair([], prev=None, avg=None, freq=None), D, CFG)
    assert r.interval_method == IntervalMethod.INSUFFICIENT_DATA
    assert r.timing_status == TimingStatus.INSUFFICIENT_DATA and r.suggested_qty is None
    assert r.confidence_level == ConfidenceLevel.LOW and "INSUFFICIENT DATA" in r.explanation


def test_retailer_frequency_fallback_when_rate_missing_is_always_low():
    r = predict_pair(pair([(D - timedelta(days=20), 5)], prev=None, avg=0, freq=30), D, CFG)
    assert r.interval_method == IntervalMethod.RETAILER_FREQUENCY and r.interval_days == 30
    assert r.confidence_level == ConfidenceLevel.LOW and "fallback" in r.explanation


def test_case15_engine_level_new_order_blends_and_resets_status():
    """A confirmed order on the business date adds one observed interval (shrinkage k=2)."""
    r = predict_pair(pair([(date(2026, 10, 8), 9), (D, 10)], prev=10, avg=8), D, CFG)
    assert r.interval_method == IntervalMethod.OBSERVED_BLENDED and r.n_observed_intervals == 1
    # prior uses the newest order: 10 / (8/30) = 37.5; blend = (1*43 + 2*37.5) / 3 = 39.33 -> 39
    assert r.interval_days == 39
    assert r.timing_status == TimingStatus.NOT_DUE and r.days_since_last_order == 0
    assert r.qty_basis["recent"] == [10, 9, 10]


def test_lapsed_pair_is_flagged_and_loses_recency_points():
    r = predict_pair(pair([(D - timedelta(days=30), 1)], prev=2, avg=3), D, CFG)  # I = 10, 30 > 25
    assert r.is_lapsed and r.factors["confidence"]["recency"] == 0
    assert "delisted or switched" in r.explanation


def test_inventory_constrained_and_out_of_stock():
    r = predict_pair(pair([(D - timedelta(days=40), 3)], prev=4, avg=4, atp=0), D, CFG)
    assert r.timing_status == TimingStatus.OVERDUE
    assert r.replenishment_status == ReplenishmentStatus.INVENTORY_CONSTRAINED
    assert r.fulfillable_qty == 0 and "cannot be fulfilled now" in r.explanation
    not_due = predict_pair(pair([(D - timedelta(days=1), 3)], prev=4, avg=4, atp=0), D, CFG)
    assert not_due.replenishment_status == ReplenishmentStatus.NOT_DUE  # constraint only matters when due


def test_stale_inventory_is_disclosed_in_explanation():
    r = predict_pair(pair([(D - timedelta(days=40), 3)], prev=4, avg=4, fresh=False), D, CFG)
    assert r.inventory_fresh is False and "confirmed before dispatch" in r.explanation


def test_implausible_quantity_lowers_confidence():
    ok = predict_pair(pair([(D - timedelta(days=5), 10)], prev=10, avg=10), D, CFG)
    bad = predict_pair(pair([(D - timedelta(days=5), 30)], prev=30, avg=10), D, CFG)
    assert bad.factors["confidence"]["implausible_penalty"] == -10
    assert bad.confidence_score == ok.confidence_score - 10


def test_money_values_are_decimal():
    r = predict_pair(pair([(D - timedelta(days=40), 3)], prev=4, avg=4, price="176.00"), D, CFG)
    assert r.opportunity_value == Decimal("704.00") and isinstance(r.fulfillable_value, Decimal)


# --------------------------------------------------------------------------- evaluation harness (fixtures)
def test_timing_backtest_uses_only_past_events():
    regular = [(date(2026, 1, 1) + timedelta(days=30 * i), 10) for i in range(4)]
    short = [(date(2026, 1, 1), 5), (date(2026, 2, 1), 5)]
    out = ev.timing_backtest({("FX1", "PX"): regular, ("FX2", "PX"): short}, {("FX1", "PX"): 10}, {}, CFG)
    assert out["eligible_pairs"] == 1 and out["predictions"] == 3
    assert out["details"][0]["method"] == "CONSUMPTION_IMPLIED"  # k=1 sees one event only
    assert out["details"][1]["method"] == "OBSERVED_BLENDED"
    assert out["mae_days"] == 0 and out["within_3_days_pct"] == 100.0


def test_timing_backtest_reports_zero_eligible_without_inventing_accuracy():
    out = ev.timing_backtest({("FX", "PX"): [(date(2026, 1, 1), 5)]}, {}, {}, CFG)
    assert out["eligible_pairs"] == 0 and out["mae_days"] is None and "cannot be measured" in out["note"]


def test_quantity_backtest_metrics():
    out = ev.quantity_backtest([ev.QtyRow(4, 3, 4), ev.QtyRow(10, 9, 8)])
    assert out["engine_rule_previous_qty"]["mae_units"] == 1.0
    assert out["baseline_global_mean"]["value"] == 7.0


# --------------------------------------------------------------------------- integration: real workbook
def _pred(client, rid, sku):
    return client.get(f"/api/intelligence/replenishment/{rid}/{sku}").json()["current"]


def test_workbook_distribution_matches_methodology(client):
    s = client.get("/api/intelligence/replenishment/summary").json()
    assert s["pairs"] == 1000
    assert s["replenishment_status"] == {"APPROACHING_REORDER": 153, "DUE_FOR_REORDER": 76,
                                         "INVENTORY_CONSTRAINED": 112, "NOT_DUE": 304, "OVERDUE": 355}
    assert s["constrained_out_of_stock"] == 52
    assert s["confidence"] == {"LOW": 298, "MEDIUM": 702}  # no HIGH from one dated order per pair
    assert s["method"] == {"CONSUMPTION_IMPLIED": 1000}
    assert "not a probability" in s["confidence_note"]


def test_case6_overdue_r068_p007(client):
    p = _pred(client, "R068", "P007")
    assert (p["interval_days"], p["expected_reorder_date"], p["days_until_due"]) == (34, "2026-11-11", -9)
    assert (p["suggested_qty"], p["atp_units"], p["replenishment_status"]) == (10, 70, "OVERDUE")
    assert (p["confidence_score"], p["confidence_level"]) == (80, "MEDIUM")
    assert Decimal(p["opportunity_value_inr"]) == Decimal("8200.00")


def test_case7_upcoming_r059_p009(client):
    p = _pred(client, "R059", "P009")
    assert p["timing_status"] == "APPROACHING_REORDER" and p["days_until_due"] == 6


def test_case9_insufficient_stock_r059_p001(client):
    p = _pred(client, "R059", "P001")
    assert p["replenishment_status"] == "INVENTORY_CONSTRAINED" and p["atp_units"] == 0
    assert p["distributor_id"] == "D006" and (p["confidence_score"], p["confidence_level"]) == (60, "LOW")
    assert "D006 shows 0 units" in p["explanation"]


def test_case5_multiple_skus_have_different_intervals(client):
    rows = client.get("/api/intelligence/replenishment/R068").json()
    assert len(rows) == 10
    assert len({r["interval_days"] for r in rows}) >= 5


def test_lapsed_example_r068_p015(client):
    p = _pred(client, "R068", "P015")
    assert p["is_lapsed"] and p["confidence_level"] == "LOW" and p["interval_days"] == 10


def test_filters_paging_and_sorting(client):
    page = client.get("/api/intelligence/replenishment", params={"status": "INVENTORY_CONSTRAINED", "limit": 5}).json()
    assert page["total"] == 112 and len(page["items"]) == 5
    assert all(i["replenishment_status"] == "INVENTORY_CONSTRAINED" for i in page["items"])
    d = client.get("/api/intelligence/replenishment", params={"distributor_id": "D006", "limit": 1000}).json()
    assert d["total"] > 0 and all(i["distributor_id"] == "D006" for i in d["items"])
    due = client.get("/api/intelligence/replenishment", params={"limit": 3}).json()["items"]
    assert due[0]["days_until_due"] <= due[1]["days_until_due"] <= due[2]["days_until_due"]


def test_runs_are_append_only_and_logged(client, session_factory):
    from sqlalchemy import func, select

    from app.db.models import ReplenishmentPrediction
    with session_factory() as db:
        before = db.scalar(select(func.count()).select_from(ReplenishmentPrediction))
    run = client.post("/api/intelligence/replenishment/run", json={}).json()
    assert run["status"] == "SUCCESS" and run["trigger"] == "MANUAL" and len(run["config_hash"]) == 16
    assert run["input_fingerprint"] and run["counts"]["pairs"] == 1000
    with session_factory() as db:
        after = db.scalar(select(func.count()).select_from(ReplenishmentPrediction))
        current = db.scalar(select(func.count()).select_from(ReplenishmentPrediction)
                            .where(ReplenishmentPrediction.is_current.is_(True)))
    assert after == before + 1000 and current == 1000
    detail = client.get("/api/intelligence/replenishment/R068/P007").json()
    assert detail["current"]["run_id"] == run["run_id"] and len(detail["history"]) >= 1
    assert all(h["is_current"] is False for h in detail["history"])


def test_single_retailer_run_only_replaces_that_retailer(client):
    other_before = _pred(client, "R059", "P001")["id"]
    run = client.post("/api/intelligence/replenishment/run", json={"retailer_id": "R068"}).json()
    assert run["scope"] == "R068" and run["counts"]["pairs"] == 10
    assert _pred(client, "R068", "P007")["run_id"] == run["run_id"]
    assert _pred(client, "R059", "P001")["id"] == other_before


def test_case8_clock_change_reruns_and_marks_stock_stale(client):
    r = client.put("/api/system/clock", json={"mode": "fixed", "fixed_datetime": "2026-12-09T12:30:00"})
    assert r.status_code == 200
    p = _pred(client, "R068", "P007")
    assert p["days_until_due"] == -28 and p["inventory_fresh"] is False
    assert "confirmed before dispatch" in p["explanation"]
    runs = client.get("/api/intelligence/runs", params={"kind": "REPLENISHMENT", "limit": 1}).json()
    assert runs[0]["trigger"] == "CLOCK_CHANGED" and runs[0]["business_date"] == "2026-12-09"
    client.put("/api/system/clock", json={"mode": None})
    assert _pred(client, "R068", "P007")["days_until_due"] == -9  # back on the snapshot date


def test_evaluation_endpoint_is_honest(client):
    out = client.post("/api/intelligence/evaluation/run").json()
    assert out["timing_backtest"]["eligible_pairs"] == 0 and out["timing_backtest"]["mae_days"] is None
    assert out["quantity_backtest"]["n"] == 1000
    assert out["quantity_backtest"]["engine_rule_previous_qty"]["mae_units"] == pytest.approx(2.829, abs=1e-3)
    assert out["diagnostics"]["pairs_older_than_retailer_frequency_pct"] == pytest.approx(71.8, abs=0.1)
    assert client.get("/api/intelligence/evaluation").json()["run_id"] == out["run_id"]


def test_unknown_pair_is_404(client):
    assert client.get("/api/intelligence/replenishment/R999").status_code == 404
