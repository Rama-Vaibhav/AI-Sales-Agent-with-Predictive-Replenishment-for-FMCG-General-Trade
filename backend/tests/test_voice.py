"""Voice layer tests. Sarvam's servers are replaced by an HTTP mock transport, so these check what this codebase
controls: the requests we send (shape, auth header, model, mode), how responses and errors are handled, and what
the call does with a transcript. They do not test Sarvam's recognition or voice quality (that needs a key).
"""
from __future__ import annotations

import json

import httpx2
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.voice.sarvam import SarvamClient, VoiceLanguageUnsupported, split_for_tts
from app.voice.service import VoiceService
from tests.conftest import make_settings

CLOCK = "2026-11-20T12:30:00"
PLACEHOLDER_KEY = "test-placeholder-not-a-key"
WAV = "UklGRiQAAABXQVZF"  # base64 of a RIFF/WAVE header, as Sarvam returns


class FakeSarvam:
    """Scripted responses per endpoint; records every request."""

    def __init__(self):
        self.requests: list[httpx2.Request] = []
        self.stt: list = []
        self.tts: list = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        queue = self.stt if request.url.path == "/speech-to-text" else self.tts
        step = queue.pop(0) if queue else (200, {"request_id": "r", "audios": [WAV]})
        if isinstance(step, Exception):
            raise step
        status, body = step
        return httpx2.Response(status, json=body)

    def of(self, path: str) -> list[httpx2.Request]:
        return [r for r in self.requests if r.url.path == path]


@pytest.fixture(scope="module")
def voice_app(tmp_path_factory):
    settings = make_settings(tmp_path_factory.mktemp("voice"), auto_ingest_on_startup=True,
                             sarvam_api_key=PLACEHOLDER_KEY, business_clock_mode="fixed",
                             business_clock_fixed_datetime=CLOCK)
    app = create_app(settings)
    fake = FakeSarvam()
    http = httpx2.Client(transport=httpx2.MockTransport(fake.handler))
    app.state.voice = VoiceService(settings, client=SarvamClient(settings, http=http))
    with TestClient(app) as client:
        yield app, client, fake


@pytest.fixture
def env(voice_app, monkeypatch):
    app, client, fake = voice_app
    fake.requests.clear()
    fake.stt.clear()
    fake.tts.clear()
    monkeypatch.setattr("app.voice.sarvam.time.sleep", lambda _s: None)
    return app, client, fake


def start(client, rid: str) -> dict:
    r = client.post("/api/calls", json={"retailer_id": rid})
    assert r.status_code == 201, r.text
    return r.json()


def speak(client, cid: str, audio: bytes = b"\x1aE\xdf\xa3fake-webm", **form):
    return client.post(f"/api/calls/{cid}/audio", files={"file": ("turn.webm", audio, "audio/webm")},
                       data={k: str(v).lower() for k, v in form.items()})


def stt_ok(transcript: str, lang: str | None = "hi-IN", prob: float | None = 0.9):
    body = {"request_id": "stt-1", "transcript": transcript, "language_code": lang}
    if prob is not None:
        body["language_probability"] = prob
    return 200, body


# --------------------------------------------------------------------------- capabilities
def test_capabilities_without_a_key_fall_back_to_browser(client):
    caps = client.get("/api/voice/capabilities").json()
    assert caps["provider"]["effective"] == "browser"
    assert "SARVAM_API_KEY" in caps["provider"]["fallback_reason"]
    assert {lang["speech_in"] for lang in caps["languages"]} == {"browser"}


def test_audio_turn_without_a_key_says_what_is_needed(client):
    r = client.post("/api/calls/NO-SUCH-CALL/audio", files={"file": ("a.webm", b"x", "audio/webm")})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "VOICE_NOT_CONFIGURED" and "SARVAM_API_KEY" in r.json()["error"]["message"]


def test_capabilities_with_sarvam(env):
    app, client, fake = env
    caps = client.get("/api/voice/capabilities").json()
    assert caps["provider"]["effective"] == "sarvam" and caps["provider"]["stt_model"] == "saaras:v4"
    by = {lang["code"]: lang for lang in caps["languages"]}
    assert all(lang["sarvam_stt"] for lang in caps["languages"])  # all workbook languages, Odia/Assamese included
    assert by["as"]["sarvam_tts"] is False and by["as"]["speech_out"] == "text"  # Bulbul has no Assamese
    assert by["or"]["sarvam_tts"] is True and by["or"]["sarvam_code"] == "od-IN"
    assert PLACEHOLDER_KEY not in json.dumps(caps)


# --------------------------------------------------------------------------- spoken turns
def test_spoken_turn_end_to_end(env):
    app, client, fake = env
    v = start(client, "R068")
    fake.stt.append(stt_ok("haan ji, main hi bol raha hoon"))
    r = speak(client, v["call_id"])
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["call"]["state"] == "GREETING"
    assert out["stt"]["heard"] is True and out["stt"]["confidence"] is None
    assert out["speech"]["clips"] == [WAV] and out["speech"]["mime"] == "audio/wav"

    (stt_req,) = fake.of("/speech-to-text")
    assert stt_req.headers["api-subscription-key"] == PLACEHOLDER_KEY
    body = stt_req.content
    for field, value in (("model", b"saaras:v4"), ("mode", b"translit"), ("language_code", b"unknown")):
        assert f'name="{field}"'.encode() in body and value in body  # rule-based engine: romanised transcript
    assert b'filename="turn.webm"' in body

    (tts_req,) = fake.of("/text-to-speech")
    sent = json.loads(tts_req.content)
    reply = [m for m in out["call"]["messages"] if m["role"] == "agent"][-1]
    assert sent == {"text": reply["text"], "language_code": "hi-IN", "speaker": "priya", "model": "bulbul:v3",
                    "enable_preprocessing": True}
    said = [m for m in out["call"]["messages"] if m["role"] == "retailer"][-1]
    assert said["language"] == "hi-Latn" and said["stt_confidence"] is None


def test_browser_recording_type_is_sent_without_codec_parameters(env):
    """Chrome labels recordings "audio/webm;codecs=opus"; Sarvam rejects that label (HTTP 400) but accepts
    "audio/webm"."""
    app, client, fake = env
    v = start(client, "R031")
    fake.stt.append(stt_ok("haan ji, main hi bol raha hoon"))
    r = client.post(f"/api/calls/{v['call_id']}/audio",
                    files={"file": ("turn.webm", b"\x1aE\xdf\xa3fake-webm", "audio/webm;codecs=opus")})
    assert r.status_code == 200, r.text
    (stt_req,) = fake.of("/speech-to-text")
    assert b"Content-Type: audio/webm\r\n" in stt_req.content and b"codecs" not in stt_req.content


def test_opening_line_speech_is_cached_per_message(env):
    app, client, fake = env
    v = start(client, "R033")
    opening = [m for m in v["messages"] if m["role"] == "agent"][0]
    url = f"/api/calls/{v['call_id']}/messages/{opening['id']}/speech"
    first = client.post(url)
    assert first.status_code == 200 and first.json()["clips"] == [WAV]
    assert client.post(url).json() == first.json()
    assert len(fake.of("/text-to-speech")) == 1  # the replay did not cost a second request
    assert client.post(f"/api/calls/{v['call_id']}/messages/999999/speech").status_code == 404


def test_recognition_failure_changes_nothing(env):
    app, client, fake = env
    v = start(client, "R024")
    fake.stt.append((403, {"error": {"message": "Invalid API key", "code": "invalid_api_key_error"}}))
    r = speak(client, v["call_id"])
    assert r.status_code == 502
    err = r.json()["error"]
    assert err["code"] == "VOICE_PROVIDER_ERROR" and err["details"]["reason"] == "AUTH"
    assert PLACEHOLDER_KEY not in r.text
    after = client.get(f"/api/calls/{v['call_id']}").json()
    assert after["state"] == v["state"] and len(after["messages"]) == len(v["messages"])


def test_synthesis_failure_still_returns_the_reply_as_text(env):
    app, client, fake = env
    v = start(client, "R014")
    fake.stt.append(stt_ok("haan ji, main hi bol raha hoon"))
    busy = (429, {"error": {"message": "Too many requests", "code": "rate_limit_exceeded_error"}})
    fake.tts += [busy, busy]
    out = speak(client, v["call_id"]).json()
    assert out["call"]["state"] == "GREETING" and out["speech"] is None
    assert out["speech_error"]["details"]["reason"] == "RATE_LIMIT"
    assert len(fake.of("/text-to-speech")) == 2  # retried once, then gave up


def test_no_speech_asks_to_repeat_and_discloses_nothing(env):
    app, client, fake = env
    v = start(client, "R066")
    fake.stt.append(stt_ok("", lang=None, prob=None))
    out = speak(client, v["call_id"], speak_reply=False).json()
    assert out["stt"]["heard"] is False and out["speech"] is None and not fake.of("/text-to-speech")
    said = [m for m in out["call"]["messages"] if m["role"] == "retailer"][-1]
    assert said["text"] == "[no speech recognised]" and said["stt_confidence"] == 0.0
    assert out["call"]["state"] == "RETAILER_VERIFICATION" and out["call"]["verified"] is False


def test_romanised_tamil_is_not_taken_for_english(env):
    app, client, fake = env
    v = start(client, "R048")
    fake.stt.append(stt_ok("aamaam, naan thaan pesuren", lang="ta-IN"))
    out = speak(client, v["call_id"], speak_reply=False).json()
    said = [m for m in out["call"]["messages"] if m["role"] == "retailer"][-1]
    assert said["language"] == "ta"
    reply = [m for m in out["call"]["messages"] if m["role"] == "agent"][-1]["text"]
    assert "Tamil" in reply  # the rule-based engine offers a Tamil-speaking colleague instead of guessing


def test_ended_call_is_refused_before_any_recognition_cost(env):
    app, client, fake = env
    v = start(client, "R095")
    client.post(f"/api/calls/{v['call_id']}/end", json={"reason": "test"})
    r = speak(client, v["call_id"])
    assert r.status_code == 409 and not fake.requests


def test_upload_limits(env, monkeypatch):
    app, client, fake = env
    v = start(client, "R081")
    assert speak(client, v["call_id"], audio=b"").status_code == 422
    monkeypatch.setattr(app.state.voice.settings, "voice_max_upload_mb", 0.001)
    r = speak(client, v["call_id"], audio=b"x" * 2000)
    assert r.status_code == 413 and r.json()["error"]["code"] == "AUDIO_TOO_LARGE"
    assert not fake.requests


def test_network_timeout_is_a_clean_error(env):
    app, client, fake = env
    v = start(client, "R057")
    fake.stt.append(httpx2.ReadTimeout("timed out"))
    r = speak(client, v["call_id"])
    assert r.status_code == 502 and r.json()["error"]["details"]["reason"] == "TIMEOUT"


# --------------------------------------------------------------------------- units
def test_assamese_speech_is_refused_without_a_request(env):
    app, client, fake = env
    with pytest.raises(VoiceLanguageUnsupported):
        app.state.voice.speak(123456, "নমস্কাৰ", "as")
    assert not fake.requests


def test_split_for_tts_respects_the_limit():
    text = ("This is a sentence. " * 300).strip()
    chunks = split_for_tts(text, limit=2500)
    assert all(len(c) <= 2500 for c in chunks) and " ".join(chunks) == text
    assert split_for_tts("") == [] and split_for_tts("Short.") == ["Short."]
    assert all(len(c) <= 100 for c in split_for_tts("x" * 450, limit=100))
