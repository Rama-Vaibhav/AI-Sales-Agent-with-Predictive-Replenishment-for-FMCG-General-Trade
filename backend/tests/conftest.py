from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.config import PROJECT_ROOT, Settings
from app.main import create_app

WORKBOOK = PROJECT_ROOT / "Marico_Synthetic_Data.xlsx"


def make_settings(tmp_path: Path, **overrides) -> Settings:
    """Test settings never read the real .env file and never contain keys."""
    base = dict(
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        workbook_path=str(WORKBOOK),
        auto_ingest_on_startup=False,
        anthropic_api_key=None,
        sarvam_api_key=None,
        llm_provider="anthropic",
        voice_provider="sarvam",
        business_clock_mode="snapshot",
        business_clock_fixed_datetime=None,
    )
    base.update(overrides)
    return Settings(_env_file=None, **base)


@pytest.fixture(scope="session")
def ingested_app(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("app")
    app = create_app(make_settings(tmp, auto_ingest_on_startup=True))
    with TestClient(app) as client:
        assert app.state.startup_ingestion_error is None
        yield app, client


@pytest.fixture
def client(ingested_app):
    app, client = ingested_app
    yield client
    client.put("/api/system/clock", json={"mode": None})  # never leak a clock override between tests


@pytest.fixture
def session_factory(ingested_app):
    return ingested_app[0].state.session_factory


def header_index(ws) -> dict[str, int]:
    return {str(c.value).strip(): c.column for c in ws[1] if c.value is not None}


@pytest.fixture
def mutated_workbook(tmp_path):
    """Returns a function that copies the real workbook, applies `fn(workbook)` and saves it."""

    def _make(fn, name: str = "mutated.xlsx") -> Path:
        target = tmp_path / name
        shutil.copy(WORKBOOK, target)
        wb = load_workbook(target)
        fn(wb)
        wb.save(target)
        return target

    return _make


@pytest.fixture(scope="module")
def fresh_app(tmp_path_factory):
    """A separately ingested app per test module, for tests that create activity (calls, orders, exceptions)."""
    tmp = tmp_path_factory.mktemp("fresh")
    app = create_app(make_settings(tmp, auto_ingest_on_startup=True))
    with TestClient(app) as client:
        assert app.state.startup_ingestion_error is None
        yield app, client


def set_fixed_clock(client, iso: str) -> None:
    r = client.put("/api/system/clock", json={"mode": "fixed", "fixed_datetime": iso})
    assert r.status_code == 200, r.text


# A fake AI engine's opening line in each preferred language's own script (the script check refuses a greeting in
# another script). Product and company names stay in Latin, as the real engines write them.
GREETINGS = {
    "Hindi": "नमस्ते, मैं Marico की AI sales assistant बोल रही हूँ। क्या मेरी बात दुकान के मालिक से हो रही है?",
    "Marathi": "नमस्कार, मी Marico ची AI sales assistant बोलत आहे. मी दुकानाच्या मालकांशी बोलत आहे का?",
    "Telugu": "నమస్కారం, నేను Marico AI sales assistant. నేను షాపు యజమానితో మాట్లాడుతున్నానా?",
    "Kannada": "ನಮಸ್ಕಾರ, ನಾನು Marico AI sales assistant. ನಾನು ಅಂಗಡಿ ಮಾಲೀಕರ ಜೊತೆ ಮಾತನಾಡುತ್ತಿದ್ದೇನೆಯೇ?",
    "Tamil": "வணக்கம், நான் Marico AI sales assistant. நான் கடை உரிமையாளரிடம் பேசுகிறேனா?",
    "Malayalam": "നമസ്കാരം, ഞാൻ Marico AI sales assistant ആണ്. ഞാൻ കടയുടമയോടാണോ സംസാരിക്കുന്നത്?",
    "Bengali": "নমস্কার, আমি Marico-র AI sales assistant। আমি কি দোকানের মালিকের সাথে কথা বলছি?",
    "Assamese": "নমস্কাৰ, মই Marico-ৰ AI sales assistant। মই দোকানৰ গৰাকীৰ সৈতে কথা পাতিছোঁ নেকি?",
    "Gujarati": "નમસ્તે, હું Marico ની AI sales assistant છું. શું હું દુકાનના માલિક સાથે વાત કરી રહી છું?",
    "Odia": "ନମସ୍କାର, ମୁଁ Marico ର AI sales assistant। ମୁଁ କଣ ଦୋକାନ ମାଲିକଙ୍କ ସହ କଥା ହେଉଛି?",
}


def greeting_for(client, retailer_id: str) -> str:
    language = client.get(f"/api/retailers/{retailer_id}").json()["preferred_language"]
    return GREETINGS.get(language, "Hello, this is Marico's AI sales assistant. Am I speaking with the shop owner?")
