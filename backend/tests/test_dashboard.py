"""Live agent dashboard endpoints: retailer list with eligibility, scenario hints, per-turn timings, the call audit
trail, and the per-retailer reset that lets the same shop be called again. Rule-based engine, no keys."""
from __future__ import annotations

import httpx2
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.voice.sarvam import SarvamClient
from app.voice.service import VoiceService
from tests.conftest import make_settings
from tests.test_voice import WAV, FakeSarvam, speak, stt_ok

CLOCK = "2026-11-20T12:30:00"


@pytest.fixture(scope="module")
def dash(tmp_path_factory):
    settings = make_settings(tmp_path_factory.mktemp("dash"), auto_ingest_on_startup=True, llm_provider="rule_based",
                             sarvam_api_key="test-placeholder-not-a-key", business_clock_mode="fixed",
                             business_clock_fixed_datetime=CLOCK)
    app = create_app(settings)
    fake = FakeSarvam()
    app.state.voice = VoiceService(settings, client=SarvamClient(
        settings, http=httpx2.Client(transport=httpx2.MockTransport(fake.handler))))
    with TestClient(app) as client:
        yield client, fake


def retailers(client) -> dict[str, dict]:
    r = client.get("/api/dashboard/retailers")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["clock"]["now"].startswith("2026-11-20T12:30")
    return {x["retailer_id"]: x for x in body["retailers"]}


def say(client, cid: str, text: str) -> dict:
    r = client.post(f"/api/calls/{cid}/message", json={"text": text})
    assert r.status_code == 200, r.text
    return r.json()


def test_retailer_list_shows_eligibility_window_language_and_voice(dash):
    client, _ = dash
    rs = retailers(client)
    assert len(rs) == 100
    r024 = rs["R024"]
    assert r024["eligible"] is True and r024["blocked_reasons"] == []
    assert r024["window_start"] and r024["window_end"] and r024["nba"]["action"] == "CALL_NOW"
    assert r024["nba"]["urgency"] is not None and r024["live_call_id"] is None
    r001 = rs["R001"]  # do-not-call in the workbook
    assert r001["eligible"] is False and any(x["code"] == "DNC" for x in r001["blocked_reasons"])
    assam = [x for x in rs.values() if x["language"] == "as"]
    assert assam and all(x["stt_available"] and not x["tts_available"] for x in assam)


def test_scenarios_have_a_sample_line_each(dash):
    client, _ = dash
    body = client.get("/api/dashboard/scenarios").json()
    assert body["identity_line"]
    assert len(body["scenarios"]) == 19 and all(s["sample_line"] for s in body["scenarios"])


def test_order_call_records_timings_and_audit_then_reset_allows_a_new_call(dash):
    client, _ = dash
    v = client.post("/api/calls", json={"retailer_id": "R024"}).json()
    cid = v["call_id"]
    opening = [m for m in v["messages"] if m["role"] == "agent"][0]
    assert isinstance(opening["tool_result"]["timings"]["llm_ms"], int)
    for line in ("haan ji, main hi bol raha hoon", "haan", "Set Wet Hair Gel 10 piece chahiye", "bas itna hi", "nahi"):
        v = say(client, cid, line)
    v = say(client, cid, "haan, confirm kar do")
    assert v["outcome"] == "ORDER_PLACED" and v["orders"]
    typed = [m for m in v["messages"] if m["role"] == "retailer"]
    assert all(m["tool_result"] == {"input": "text"} for m in typed)
    assert all("llm_ms" in m["tool_result"]["timings"] for m in v["messages"] if m["role"] == "agent")

    audit = client.get(f"/api/calls/{cid}/audit").json()
    actions = {a["action"] for a in audit}
    assert {"CALL_STARTED", "CALL_STATE", "CALL_ENDED"} <= actions

    # a second connected call the same day is refused by the contact rules...
    assert client.post("/api/calls", json={"retailer_id": "R024"}).status_code == 409
    assert retailers(client)["R024"]["eligible"] is False
    # ...until the retailer's test activity is reset
    r = client.post("/api/dashboard/retailers/R024/reset")
    assert r.status_code == 200, r.text
    deleted = r.json()["deleted"]
    assert deleted["calls"] == 1 and deleted["orders"] == 1 and deleted["inventory_ledger"] >= 1
    assert client.get(f"/api/calls/{cid}").status_code == 404
    assert retailers(client)["R024"]["eligible"] is True
    again = client.post("/api/calls", json={"retailer_id": "R024"})
    assert again.status_code == 201, again.text
    client.post("/api/dashboard/retailers/R024/reset")  # ends the live call too
    assert retailers(client)["R024"]["live_call_id"] is None


def test_reset_keeps_workbook_do_not_call(dash):
    client, _ = dash
    assert client.post("/api/dashboard/retailers/R001/reset").status_code == 200
    assert retailers(client)["R001"]["eligible"] is False
    assert client.post("/api/dashboard/retailers/NOPE/reset").status_code == 404


def test_spoken_turn_records_stt_llm_tts_timings_and_manual_language(dash):
    client, fake = dash
    fake.requests.clear()
    v = client.post("/api/calls", json={"retailer_id": "R033"}).json()
    cid = v["call_id"]
    opening = [m for m in v["messages"] if m["role"] == "agent"][0]
    client.post(f"/api/calls/{cid}/messages/{opening['id']}/speech")
    fake.stt.append(stt_ok("haan ji, main hi bol raha hoon"))
    r = speak(client, cid, language_code="hi-IN")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["speech"]["clips"] == [WAV] and "cached" not in out["speech"]
    stt_req = fake.of("/speech-to-text")[-1]
    assert b'name="language_code"' in stt_req.content and b"hi-IN" in stt_req.content
    agents = [m for m in out["call"]["messages"] if m["role"] == "agent"]
    t_open, t_last = agents[0]["tool_result"]["timings"], agents[-1]["tool_result"]["timings"]
    assert isinstance(t_open["tts_ms"], int)
    assert {"stt_ms", "llm_ms", "tts_ms"} <= set(t_last) and all(isinstance(t_last[k], int) for k in t_last)
    heard = [m for m in out["call"]["messages"] if m["role"] == "retailer"][-1]["tool_result"]
    assert heard["input"] == "voice" and heard["stt_language_code"] == "hi-IN" and heard["stt_requested_language"] == "hi-IN"
    bad = speak(client, cid, language_code="xx-IN")
    assert bad.status_code == 422
    client.post("/api/dashboard/retailers/R033/reset")
