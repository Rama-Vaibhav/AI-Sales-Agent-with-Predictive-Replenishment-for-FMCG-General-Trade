"""Phase 4: Next Best Action engine (gates, scoring, timing, objectives), assortment engine and APIs."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo


from app.config import PROJECT_ROOT, load_intelligence_config
from app.domain.enums import ConfidenceLevel, NbaAction, OpportunityKind, TimingStatus
from app.intelligence.assortment import PeerStats, StockInfo, candidates_for_retailer
from app.intelligence.nba import (
    CallRecord,
    OpportunityIn,
    RetailerNbaInput,
    decide_all,
    dial_eligibility,
    next_window_start,
    percentile_ranks,
)
from tests.conftest import set_fixed_clock

CFG = load_intelligence_config(PROJECT_ROOT / "config" / "intelligence.yaml")
IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 11, 20, 12, 30, tzinfo=IST)  # inside a 12:00-14:00 window


def opp(sku="P1", status=TimingStatus.OVERDUE, d=-5, qty=10, atp=100, conf=ConfidenceLevel.MEDIUM, fresh=True,
        price="100.00", lapsed=False, pid=1) -> OpportunityIn:
    return OpportunityIn(prediction_id=pid, sku_id=sku, product_label=f"Fixture {sku}", timing_status=status,
                         days_until_due=d, expected_reorder_date=NOW.date() + timedelta(days=d), is_lapsed=lapsed,
                         suggested_qty=qty, atp_units=atp, inventory_fresh=fresh, moq=1,
                         billing_price=Decimal(price), confidence_level=conf)


def retailer(rid="FX1", preds=None, segment="Medium", window=(time(12), time(14)), **kw) -> RetailerNbaInput:
    return RetailerNbaInput(retailer_id=rid, name="Fixture Store", city="Pune", segment=segment,
                            distributor_id="DX", window_start=window[0], window_end=window[1],
                            window_text=f"{window[0]:%H:%M}-{window[1]:%H:%M}",
                            predictions=[opp()] if preds is None else preds, **kw)


def decide(r: RetailerNbaInput, now=NOW, others=()):
    return decide_all([r, *others], now, CFG)[r.retailer_id]


# --------------------------------------------------------------------------- gates
def test_dnc_beats_a_high_opportunity():
    d = decide(retailer(dnc=True, dnc_source="WORKBOOK", preds=[opp(pid=i, sku=f"P{i}") for i in range(6)]))
    assert d.action == NbaAction.SKIP_CALL and d.queue_section == "skipped"
    assert d.eligibility["G1_dnc"]["passed"] is False and "6 overdue" in d.explanation


def test_complaint_takes_precedence_over_sales_and_callbacks():
    d = decide(retailer(open_complaints=[{"id": 7, "category": "WRONG_QUANTITY", "created": NOW}],
                        pending_callbacks=[{"id": 1, "scheduled_for": NOW, "requested_text": "now"}]))
    assert d.action == NbaAction.RESOLVE_COMPLAINT and d.queue_section == "service"


def test_pending_human_escalation_routes_to_human():
    d = decide(retailer(blocking_escalations=[{"id": 3, "reason": "HUMAN_REQUESTED", "created": NOW}]))
    assert d.action == NbaAction.HUMAN_ESCALATION


def test_future_callback_is_scheduled_at_requested_time_and_outranks_window():
    at = datetime(2026, 11, 20, 17, 0, tzinfo=IST)  # outside the 12-14 preferred window
    d = decide(retailer(pending_callbacks=[{"id": 1, "scheduled_for": at, "requested_text": "after 5 PM"}]))
    assert d.action == NbaAction.SCHEDULE_CALLBACK and d.recommended_contact_at == at and d.expires_at == at
    assert "HANDLE_CALLBACK" in d.objectives


def test_due_callback_is_call_now_even_outside_window_and_cooldown():
    at = datetime(2026, 11, 20, 17, 0, tzinfo=IST)
    now = at + timedelta(minutes=20)
    d = decide(retailer(pending_callbacks=[{"id": 1, "scheduled_for": at, "requested_text": "after 5 PM"}],
                        calls=[CallRecord(at - timedelta(hours=5), "CALLBACK")]), now=now)
    assert d.action == NbaAction.CALL_NOW and d.queue_section == "callbacks"
    assert d.objectives[0] == "HANDLE_CALLBACK" and "RECOMMEND_REPLENISHMENT" in d.objectives


def test_three_failed_attempts_in_7_days_is_no_action():
    calls = [CallRecord(NOW - timedelta(days=k), "NO_ANSWER") for k in (1, 2, 3)]
    d = decide(retailer(calls=calls))
    assert d.action == NbaAction.NO_ACTION and d.exclusion_reasons[0]["code"] == "ATTEMPT_LIMIT"


def test_retry_gap_schedules_after_four_hours():
    d = decide(retailer(calls=[CallRecord(NOW - timedelta(hours=1), "BUSY")], window=(time(10), time(19))))
    assert d.action == NbaAction.SCHEDULE_CALL
    assert d.recommended_contact_at == NOW + timedelta(hours=3)  # 4 h after the attempt, inside the window


def test_decline_cooldown_defers_three_days():
    d = decide(retailer(calls=[CallRecord(NOW - timedelta(days=1), "DECLINED")]))
    assert d.action == NbaAction.SCHEDULE_CALL
    assert d.recommended_contact_at.date() == (NOW - timedelta(days=1) + timedelta(days=3)).date()
    assert d.exclusion_reasons[0]["code"] == "CONTACT_COOLDOWN"


def test_connected_call_in_last_24h_defers():
    d = decide(retailer(calls=[CallRecord(NOW - timedelta(hours=2), "ORDER_PLACED")]))
    assert d.action == NbaAction.SCHEDULE_CALL and d.recommended_contact_at.date() == date(2026, 11, 21)


def test_out_of_stock_only_opportunities_are_no_action_constrained():
    d = decide(retailer(preds=[opp(atp=0)]))
    assert d.action == NbaAction.NO_ACTION and d.queue_section == "constrained"
    assert d.exclusion_reasons[0]["code"] == "INVENTORY_CONSTRAINED"


def test_partially_stocked_opportunity_is_still_fulfillable():
    d = decide(retailer(preds=[opp(qty=10, atp=4)]))
    assert d.action == NbaAction.CALL_NOW and d.eligibility["G6_opportunity"]["fulfillable"] == 1


def test_later_approaching_is_scheduled_two_days_before_due():
    d = decide(retailer(preds=[opp(status=TimingStatus.APPROACHING_REORDER, d=6)]))
    assert d.action == NbaAction.SCHEDULE_CALL
    assert d.recommended_contact_at == datetime(2026, 11, 24, 12, 0, tzinfo=IST)


def test_no_opportunity_is_no_action_with_next_review():
    d = decide(retailer(preds=[opp(status=TimingStatus.NOT_DUE, d=20)]))
    assert d.action == NbaAction.NO_ACTION and "Next review 8 Dec 2026" in d.explanation


def test_no_history_is_no_action():
    d = decide(retailer(preds=[]))
    assert d.action == NbaAction.NO_ACTION and "No usable purchase history" in d.explanation


# --------------------------------------------------------------------------- timing (G7)
def test_window_open_calls_now_and_expires_at_window_end():
    d = decide(retailer())
    assert d.action == NbaAction.CALL_NOW and d.expires_at == datetime(2026, 11, 20, 14, 0, tzinfo=IST)


def test_window_later_today_and_passed():
    later = decide(retailer(window=(time(17), time(19))))
    assert later.action == NbaAction.SCHEDULE_CALL
    assert later.recommended_contact_at == datetime(2026, 11, 20, 17, 0, tzinfo=IST)
    passed = decide(retailer(window=(time(10), time(12))))
    assert passed.recommended_contact_at == datetime(2026, 11, 21, 10, 0, tzinfo=IST)


def test_next_window_start_helper():
    assert next_window_start(NOW, time(12), time(14)) == NOW
    assert next_window_start(NOW.replace(hour=14), time(12), time(14)) == datetime(2026, 11, 21, 12, tzinfo=IST)


# --------------------------------------------------------------------------- scoring
def test_low_confidence_ranks_below_medium_with_same_value_and_urgency():
    a = retailer("FA", preds=[opp(conf=ConfidenceLevel.MEDIUM)])
    b = retailer("FB", preds=[opp(conf=ConfidenceLevel.LOW)])
    out = decide_all([a, b], NOW, CFG)
    assert out["FA"].priority_score > out["FB"].priority_score


def test_stale_inventory_halves_fulfillability():
    fresh = decide(retailer(preds=[opp(fresh=True)]))
    stale = decide(retailer(preds=[opp(fresh=False)]))
    assert stale.score_breakdown["fulfillability"]["value"] == fresh.score_breakdown["fulfillability"]["value"] / 2
    assert "not current" in stale.explanation


def test_score_breakdown_is_transparent_and_weights_add_up():
    d = decide(retailer())
    b = d.score_breakdown
    parts = sum(b[k]["points"] for k in ("urgency", "value", "confidence", "fulfillability", "segment"))
    assert b["total"] == round(parts) + b["attempt_penalty"]["points"]
    assert d.priority_tier == "P1" and b["urgency"]["value"] == 1.0  # overdue


def test_weak_score_is_no_action():
    weak = retailer("FW", segment="Low", preds=[opp(status=TimingStatus.APPROACHING_REORDER, d=2,
                                                       conf=ConfidenceLevel.LOW, price="1.00")],
                    calls=[CallRecord(NOW - timedelta(days=5), "NO_ANSWER"), CallRecord(NOW - timedelta(days=4), "BUSY")])
    rich = retailer("FR", preds=[opp(price="1000.00")])
    d = decide_all([weak, rich], NOW, CFG)["FW"]
    assert d.priority_score < 35 and d.action == NbaAction.NO_ACTION
    assert d.exclusion_reasons[0]["code"] == "SCORE_BELOW_THRESHOLD"


def test_percentile_ranks():
    assert percentile_ranks({"a": Decimal(1)}) == {"a": 1.0}
    pr = percentile_ranks({"a": Decimal(1), "b": Decimal(2), "c": Decimal(2), "d": Decimal(5)})
    assert pr == {"a": 0.0, "b": 0.5, "c": 0.5, "d": 1.0}


# --------------------------------------------------------------------------- dial-time eligibility
def test_dial_eligibility_blocks_outside_window_but_allows_due_callback():
    r = retailer(window=(time(17), time(19)))
    assert [x["code"] for x in dial_eligibility(r, NOW, CFG)] == ["OUTSIDE_CALLING_WINDOW"]
    r.pending_callbacks = [{"id": 1, "scheduled_for": NOW - timedelta(minutes=5), "requested_text": "now"}]
    assert dial_eligibility(r, NOW, CFG) == []
    assert dial_eligibility(retailer(dnc=True, dnc_source="RETAILER_REQUEST"), NOW, CFG)[0]["code"] == "DNC"


# --------------------------------------------------------------------------- assortment rules (§3.8)
def _products():
    rows = [("P001", "Parachute", "Parachute Coconut Oil", "500 ml", 500), ("P002", "Parachute", "Parachute Coconut Oil", "200 ml", 200),
            ("P006", "Saffola", "Saffola Gold", "1 litre", 1000), ("P007", "Saffola", "Saffola Gold", "5 litre", 5000),
            ("P009", "Saffola", "Saffola Oats", "500 g", 500), ("P010", "Saffola", "Saffola Oats", "1 kg", 1000),
            ("P011", "Saffola", "Saffola Masala Oats", "40 g", 40), ("P013", "Livon", "Livon Serum", "50 ml", 50),
            ("P014", "Set Wet", "Set Wet Hair Gel", "250 g", 250), ("P017", "Nihar", "Nihar Naturals Coconut Oil", "200 ml", 200)]
    return [SimpleNamespace(sku_id=s, brand=b, product_name=n, pack_size_text=ps, pack_base_qty=q, moq_units=1)
            for s, b, n, ps, q in rows]


PEERS = PeerStats({"Low": 4}, {("Low", "P014"): 3, ("Low", "P013"): 1}, {("Low", "P014"): [3, 4]}, {"P013": [5]})


def _cands(label, bought, preferred=(), stock=None, declined=()):
    stock = stock or {p.sku_id: StockInfo(50, "Available") for p in _products()}
    return candidates_for_retailer(label=label, segment="Low", bought=set(bought), preferred_brands=list(preferred),
                                   products=_products(), stock=stock, peers=PEERS, declined_skus=set(declined))


def test_oats_label_only_suggests_unbought_oats():
    c, _ = _cands("Saffola Oats cross-sell", {"P009", "P010"})
    assert [x.sku_id for x in c] == ["P011"]
    c, _ = _cands("Saffola Oats cross-sell", {"P009", "P010", "P011"})
    assert c == []  # already buys every oats SKU: nothing


def test_trade_up_requires_200ml_and_not_500ml():
    assert [x.sku_id for x in _cands("Parachute 200 ml to 500 ml trade-up", {"P002"})[0]] == ["P001"]
    assert _cands("Parachute 200 ml to 500 ml trade-up", {"P002", "P001"})[0] == []
    assert _cands("Parachute 200 ml to 500 ml trade-up", {"P009"})[0] == []


def test_saffola_gold_label_is_replenishment_if_bought_else_entry_pack_cross_sell():
    assert _cands("Saffola Gold replenishment", {"P007"})[0] == []
    c, _ = _cands("Saffola Gold replenishment", {"P009"})
    assert [(x.sku_id, x.kind) for x in c] == [("P006", OpportunityKind.CROSS_SELL)]


def test_ranking_prefers_preferred_brand_then_available_stock():
    stock = {p.sku_id: StockInfo(50, "Available") for p in _products()}
    stock["P013"] = StockInfo(11, "Low stock")
    c, _ = _cands("Livon / Set Wet personal care cross-sell", {"P009"}, preferred=["Livon", "Set Wet"], stock=stock)
    assert [x.sku_id for x in c[:2]] == ["P014", "P013"] and c[0].trial_qty == 4  # peer median 3.5 -> 4


def test_declined_and_out_of_stock_candidates_are_rejected_with_reasons():
    stock = {p.sku_id: StockInfo(50, "Available") for p in _products()}
    stock["P013"] = StockInfo(0, "Out of stock")
    c, rej = _cands("Livon / Set Wet personal care cross-sell", set(), stock=stock, declined={"P014"})
    assert c == [] and {r["sku_id"] for r in rej} == {"P013", "P014"}


def test_preferred_brand_never_bought_is_an_assortment_gap_question():
    c, _ = _cands("No clear opportunity", {"P009"}, preferred=["Nihar"])
    assert c[0].kind == OpportunityKind.ASSORTMENT_GAP and c[0].talking_point.startswith("Do you keep Nihar?")


# --------------------------------------------------------------------------- integration (real workbook)
def test_queue_at_1230_and_worked_examples(client):
    set_fixed_clock(client, "2026-11-20T12:30:00")
    summary = client.get("/api/intelligence/next-best-actions/summary").json()
    assert summary["sections"]["skipped"] == 3 and sum(summary["sections"].values()) == 100
    assert summary["run"]["trigger"] == "CLOCK_CHANGED"
    r068 = client.get("/api/intelligence/next-best-actions/R068").json()["current"]
    assert r068["action"] == "CALL_NOW" and r068["can_start_call"] and r068["priority_tier"] in ("P1", "P2", "P3")
    assert r068["objectives"] == ["RECOMMEND_REPLENISHMENT", "SUGGEST_CROSS_SELL"]
    assert r068["cross_sell"]["sku_id"] == "P014" and r068["cross_sell"]["trial_qty"] == 4
    assert any(o["sku_id"] == "P007" and o["days_until_due"] == -9 for o in r068["opportunities"])
    r001 = client.get("/api/intelligence/next-best-actions/R001").json()["current"]
    assert r001["action"] == "SKIP_CALL" and "6 overdue, 1 due" in r001["explanation"]
    assert r001["can_start_call"] is False
    intel = client.get("/api/intelligence/retailers/R068").json()
    assert [a["sku_id"] for a in intel["assortment_opportunities"]][:2] == ["P014", "P013"]
    assert intel["next_best_action"]["id"] == r068["id"] and len(intel["predictions"]) == 10


def test_queue_sections_and_ordering(client):
    set_fixed_clock(client, "2026-11-20T12:30:00")
    rows = client.get("/api/intelligence/next-best-actions").json()
    assert len(rows) == 100
    call_now = [r for r in rows if r["queue_section"] == "call_now"]
    assert call_now and all(r["contact_window"] == "12:00-14:00" for r in call_now)
    scores = [r["priority_score"] for r in call_now]
    assert scores == sorted(scores, reverse=True)
    skipped = client.get("/api/intelligence/next-best-actions", params={"section": "skipped"}).json()
    assert {r["retailer_id"] for r in skipped} == {"R001", "R025", "R082"}


def test_clock_moves_window_and_actions_are_superseded_not_deleted(client):
    set_fixed_clock(client, "2026-11-20T12:30:00")
    first = client.get("/api/intelligence/next-best-actions/R068").json()["current"]
    set_fixed_clock(client, "2026-11-20T15:30:00")
    detail = client.get("/api/intelligence/next-best-actions/R068").json()
    assert detail["current"]["action"] == "SCHEDULE_CALL"
    assert detail["current"]["recommended_contact_at"].startswith("2026-11-21T06:30")  # 12:00 IST next day, in UTC
    assert any(h["id"] == first["id"] and h["status"] == "SUPERSEDED" for h in detail["history"])


def test_expired_action_triggers_auto_refresh(client, session_factory, ingested_app):
    """Actions generated at 10:00 expire when calling windows open or close later that day. The run is pinned to
    10:00: in snapshot mode it would carry the real time of day, and after the last window closes (evening IST)
    nothing is left to expire before midnight."""
    from app.core.clock import ClockState
    from app.intelligence.nba_runs import nba_is_stale
    app = ingested_app[0]
    cfg = app.state.intelligence_config
    set_fixed_clock(client, "2026-11-20T10:00:00")
    assert client.post("/api/intelligence/next-best-actions/run", json={}).json()["status"] == "SUCCESS"
    with session_factory() as db:
        later = ClockState("fixed", "test", datetime(2026, 11, 20, 23, 59, tzinfo=IST), date(2026, 11, 20),
                           date(2026, 11, 20), "Asia/Kolkata")
        assert nba_is_stale(db, later, cfg) == "a current action expired (calling window opened or closed)"


def test_manual_nba_run_endpoint(client):
    run = client.post("/api/intelligence/next-best-actions/run", json={}).json()
    assert run["kind"] == "NBA" and run["status"] == "SUCCESS" and run["counts"]["retailers"] == 100
