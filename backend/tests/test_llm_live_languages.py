"""Live check of the AI engine in every workbook language (costs a little API usage). Not in the default run:

    cd backend && uv run pytest -m llm tests/test_llm_live_languages.py -v

For each language a retailer who prefers it places an order by speaking that language in its own script:
identity -> order a product they are due for -> "that's all" (and "no" to any offer) -> "yes, place the order".
Asserted (backend facts, not wording): identity verified; the agent greets and reads back in the right script;
the order holds exactly the requested product and quantity; the confirmation was the retailer's own words.
A summary per language is written to docs/language_check.json for the testing report.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.conversation.language import script_language
from app.main import create_app
from app.services.confirmation import normalise_text
from tests.conftest import make_settings

pytestmark = pytest.mark.llm
OUT = Path(__file__).resolve().parents[2] / "docs" / "language_check.json"

# language: retailer, business time, expected script of the agent's replies (None = Latin), phrases
# (verify, order, done, no, confirm). The greeting follows the retailer's preferred language; the replies follow the
# language the retailer actually speaks.
CASES = {
    "Hindi": ("R044", "12:30", {"hi"}, ("हाँ जी, मैं ही बोल रहा हूँ", "{p} के {q} पीस चाहिए", "बस इतना ही",
                                         "नहीं, बस इतना ही", "हाँ, ऑर्डर कर दो")),
    "Hinglish": ("R024", "12:30", {None}, ("haan ji, main hi bol raha hoon", "{p} {q} piece chahiye", "bas itna hi",
                                           "nahi, bas itna hi", "haan, confirm kar do")),
    "English": ("R022", "12:30", {None}, ("yes, speaking", "I need {q} pieces of {p}", "that's all",
                                          "no, that's all", "yes, please place the order")),
    "Tamil": ("R052", "12:30", {"ta"}, ("ஆமா, நான் தான் பேசுறேன்", "{p} {q} பீஸ் வேணும்", "அவ்வளவு தான்",
                                        "வேண்டாம், அவ்வளவு தான்", "சரி, ஆர்டர் போடுங்க")),
    "Telugu": ("R034", "12:30", {"te"}, ("అవును, నేనే మాట్లాడుతున్నాను", "{p} {q} పీసులు కావాలి", "అంతే",
                                         "వద్దు, అంతే", "అవును, ఆర్డర్ పెట్టండి")),
    "Kannada": ("R095", "12:30", {"kn"}, ("ಹೌದು, ನಾನೇ ಮಾತಾಡ್ತಿದ್ದೀನಿ", "{p} {q} ಪೀಸ್ ಬೇಕು", "ಅಷ್ಟೇ",
                                          "ಬೇಡ, ಅಷ್ಟೇ", "ಹೌದು, ಆರ್ಡರ್ ಮಾಡಿ")),
    "Malayalam": ("R036", "12:30", {"ml"}, ("അതെ, ഞാൻ തന്നെയാണ് സംസാരിക്കുന്നത്", "{p} {q} പീസ് വേണം",
                                            "അത്ര മാത്രം", "വേണ്ട, അത്ര മാത്രം", "അതെ, ഓർഡർ ചെയ്യൂ")),
    "Marathi": ("R048", "12:30", {"hi", "mr"}, ("हो, मीच बोलतोय", "{p} चे {q} पीस हवेत", "एवढंच",
                                                "नको, एवढंच", "हो, ऑर्डर करा")),
    "Bengali": ("R057", "12:30", {"bn"}, ("হ্যাঁ, আমিই বলছি", "{p} {q} পিস লাগবে", "এটুকুই",
                                          "না, এটুকুই", "হ্যাঁ, অর্ডার দিন")),
    "Gujarati": ("R066", "12:30", {"gu"}, ("હા, હું જ બોલું છું", "{p} ના {q} પીસ જોઈએ", "બસ આટલું જ",
                                           "ના, બસ આટલું જ", "હા, ઓર્ડર કરો")),
    "Odia": ("R018", "12:30", {"or"}, ("ହଁ, ମୁଁ କହୁଛି", "{p} {q} ପିସ୍ ଦରକାର", "ଏତିକି ହିଁ",
                                       "ନା, ଏତିକି ହିଁ", "ହଁ, ଅର୍ଡର କରନ୍ତୁ")),
    "Assamese": ("R020", "10:30", {"as", "bn"}, ("হয়, মইয়েই কৈছোঁ", "{p} {q} টা পিচ লাগে", "ইমানেই",
                                                  "নালাগে, ইমানেই", "হয়, অৰ্ডাৰ দিয়ক")),
}
RESULTS: dict[str, dict] = {}


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    env = Settings()
    if env.gemini_api_key is None:
        pytest.skip("GEMINI_API_KEY is not set")
    app = create_app(make_settings(tmp_path_factory.mktemp("langs"), auto_ingest_on_startup=True,
                                   business_clock_mode="fixed", business_clock_fixed_datetime="2026-11-20T12:30:00",
                                   llm_provider="gemini", gemini_api_key=env.gemini_api_key.get_secret_value(),
                                   gemini_model=env.gemini_model))
    with TestClient(app) as client:
        yield client
    merged = json.loads(OUT.read_text()) if OUT.exists() else {}  # re-running one language keeps the others
    merged.update(RESULTS)
    OUT.write_text(json.dumps({k: merged[k] for k in CASES if k in merged}, ensure_ascii=False, indent=1))


def _agents(v):
    return [m for m in v["messages"] if m["role"] == "agent"]


@pytest.mark.parametrize("language", list(CASES))
def test_order_call_in_language(live, language):
    client = live
    rid, at, scripts, (p_verify, p_order, p_done, p_no, p_confirm) = CASES[language]
    client.put("/api/system/clock", json={"mode": "fixed", "fixed_datetime": f"2026-11-20T{at}:00"})
    nba = client.get(f"/api/intelligence/next-best-actions/{rid}").json()["current"]
    assert nba and nba["can_start_call"], f"{rid} is not callable at {at}"
    opp = max(nba["opportunities"], key=lambda o: o["fulfillable_qty"] or 0)
    qty = min(5, opp["fulfillable_qty"])
    assert qty >= 1
    product, sku = opp["product"], opp["sku_id"]

    timings: list[float] = []
    started = time.time()
    v = client.post("/api/calls", json={"retailer_id": rid, "nba_id": nba["id"]}).json()
    timings.append(time.time() - started)
    cid = v["call_id"]
    opening = _agents(v)[0]["text"]

    def say(text):
        t = time.time()
        r = client.post(f"/api/calls/{cid}/message", json={"text": text})
        timings.append(time.time() - t)
        assert r.status_code == 200, r.text
        return r.json()

    record = {"retailer": rid, "product": product, "qty": qty, "opening": opening}
    RESULTS[language] = record
    v = say(p_verify)
    record["verified"] = v["verified"]
    assert v["verified"], f"identity not verified: {_agents(v)[-1]['text']}"
    v = say(p_order.format(p=product, q=qty))
    v = say(p_done)
    for _ in range(2):  # a replenishment or cross-sell offer may come first: decline it
        if v["state"] == "AWAITING_CONFIRMATION" or v["ended"]:
            break
        v = say(p_no)
    record["read_back"] = _agents(v)[-1]["text"]
    for _ in range(2):  # a failed turn or a re-read may need the yes once more
        if v["orders"] or v["ended"]:
            break
        v = say(p_confirm)
    record.update(state=v["state"], outcome=v["outcome"], seconds=[round(t, 1) for t in timings],
                  failed_turns=sum(bool((m["tool_result"] or {}).get("failed")) for m in _agents(v)),
                  orders=[[(ln["sku_id"], ln["quantity_units"]) for ln in o["lines"]] for o in v["orders"]],
                  opening_script=script_language(opening), read_back_script=script_language(record["read_back"]))
    greeting_scripts = scripts | ({"hi", None} if language in ("English", "Hinglish") else set())
    assert script_language(opening) in greeting_scripts, f"greeting in wrong script: {opening}"
    assert script_language(record["read_back"]) in scripts, f"read-back in wrong script: {record['read_back']}"
    assert len(v["orders"]) == 1, f"no order; last reply: {_agents(v)[-1]['text']}"
    order = v["orders"][0]
    assert [(ln["sku_id"], ln["quantity_units"]) for ln in order["lines"]] == [(sku, qty)]
    assert order["confirmation_quote"] and normalise_text(order["confirmation_quote"]) in normalise_text(p_confirm)
