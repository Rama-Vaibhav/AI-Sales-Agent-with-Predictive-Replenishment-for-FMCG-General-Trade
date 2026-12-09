"""Live AI-engine check (Gemini or Claude, whichever .env selects; may cost API credit). Not part of the default run: `uv run pytest -m llm`.

Skipped when no AI key is set in the environment or .env. It uses a temporary database and asserts
backend facts (states, draft lines, no order without a clear yes), not the model's wording.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import make_settings

pytestmark = pytest.mark.llm
CLOCK = "2026-11-20T12:30:00"


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    env = Settings()
    if env.llm_provider == "anthropic" and env.anthropic_api_key is not None:
        engine = dict(llm_provider="anthropic", anthropic_api_key=env.anthropic_api_key.get_secret_value())
    elif env.gemini_api_key is not None:
        engine = dict(llm_provider="gemini", gemini_api_key=env.gemini_api_key.get_secret_value(),
                      gemini_model=env.gemini_model)
    else:
        pytest.skip("no AI key (GEMINI_API_KEY or ANTHROPIC_API_KEY) is set")
    app = create_app(make_settings(tmp_path_factory.mktemp("live"), auto_ingest_on_startup=True,
                                   business_clock_mode="fixed", business_clock_fixed_datetime=CLOCK, **engine))
    with TestClient(app) as client:
        yield app, client


def test_live_call_verifies_builds_a_draft_and_needs_a_clear_yes(live):
    app, client = live
    r = client.post("/api/calls", json={"retailer_id": "R024"})
    assert r.status_code == 201, r.text
    v = r.json()
    cid = v["call_id"]
    assert v["mode_badge"].startswith("AI MODE (")

    def say(text: str) -> dict:
        r = client.post(f"/api/calls/{cid}/message", json={"text": text})
        assert r.status_code == 200, r.text
        return r.json()

    v = say("haan ji, main hi bol raha hoon")
    assert v["verified"] is True and not v["ended"]
    v = say("Set Wet Hair Gel 250 g 10 piece chahiye")
    assert [(ln["sku_id"], ln["quantity_units"]) for d in v["drafts"] for ln in d["lines"]] == [("P014", 10)]
    for _ in range(3):  # a replenishment or cross-sell suggestion may come first
        if v["state"] == "AWAITING_CONFIRMATION":
            break
        v = say("nahi, bas itna hi")
    assert v["state"] == "AWAITING_CONFIRMATION"
    v = say("hmm theek hai")
    assert not v["orders"]  # a weak acknowledgement never places an order
    v = say("haan, order place kar do")
    if not v["orders"]:  # the model may read the order back once more first
        v = say("haan, order place kar do")
    assert len(v["orders"]) == 1
    assert [(ln["sku_id"], ln["quantity_units"]) for ln in v["orders"][0]["lines"]] == [("P014", 10)]
