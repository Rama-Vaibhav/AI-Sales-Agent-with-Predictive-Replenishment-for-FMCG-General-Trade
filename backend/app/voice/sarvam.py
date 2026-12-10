"""Sarvam AI REST client: speech-to-text (POST /speech-to-text) and text-to-speech (POST /text-to-speech).

Facts this relies on, from Sarvam's API reference (read 2026-12-09):
* Auth header `api-subscription-key`. Auth failures are HTTP 403; 402 = credits exhausted; 429 = rate limits;
  400/422 = invalid request. Errors look like {"error": {"message", "code"}}. Retry only 429/500/502/503.
* STT: multipart `file`, `model` (saaras:v4), `mode` (transcribe | translate | verbatim | translit | codemix),
  `language_code` ("unknown" = auto-detect). Response: `transcript`, `language_code`, and
  `language_probability` (confidence in the detected *language* only). There is no transcript confidence.
  The sync endpoint is meant for clips under about 30 seconds.
* TTS: JSON `text` (1-2,500 chars), `language_code`, `speaker` (model-specific), `model`, `enable_preprocessing`.
  Response {"audios": [base64 WAV]}. Assamese (as-IN) is not a TTS language.
The key is read from settings at request time and never logged.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field

import httpx2

from app.config import Settings
from app.core.errors import DomainError

log = logging.getLogger("app.voice.sarvam")

# internal language codes (app/conversation/language.py) <-> Sarvam BCP-47 codes
TO_SARVAM = {"en": "en-IN", "hi": "hi-IN", "hi-Latn": "hi-IN", "mr": "mr-IN", "ta": "ta-IN", "te": "te-IN",
             "kn": "kn-IN", "ml": "ml-IN", "bn": "bn-IN", "as": "as-IN", "gu": "gu-IN", "or": "od-IN"}
FROM_SARVAM = {"en-IN": "en", "hi-IN": "hi", "mr-IN": "mr", "ta-IN": "ta", "te-IN": "te", "kn-IN": "kn",
               "ml-IN": "ml", "bn-IN": "bn", "as-IN": "as", "gu-IN": "gu", "od-IN": "or"}
STT_LANGUAGES = frozenset({"hi-IN", "bn-IN", "kn-IN", "ml-IN", "mr-IN", "od-IN", "pa-IN", "ta-IN", "te-IN", "en-IN",
                           "gu-IN", "as-IN", "ur-IN", "ne-IN", "kok-IN", "ks-IN", "sd-IN", "sa-IN", "sat-IN",
                           "mni-IN", "brx-IN", "mai-IN", "doi-IN"})
TTS_LANGUAGES = frozenset({"bn-IN", "en-IN", "gu-IN", "hi-IN", "kn-IN", "ml-IN", "mr-IN", "od-IN", "pa-IN", "ta-IN",
                           "te-IN"})
TTS_MAX_CHARS = 2500
_RETRYABLE = {429, 500, 502, 503}
_NO_RETRY_CODES = {"seat_budget_exhausted_error", "insufficient_quota_error"}


class VoiceProviderError(DomainError):
    status_code = 502
    code = "VOICE_PROVIDER_ERROR"


class VoiceLanguageUnsupported(DomainError):
    status_code = 422
    code = "VOICE_LANGUAGE_UNSUPPORTED"


@dataclass
class SttResult:
    transcript: str
    language_code: str | None
    language_probability: float | None
    model: str
    mode: str
    request_id: str | None = None


@dataclass
class TtsResult:
    clips: list[str]  # base64 audio, played in order
    mime: str
    language_code: str
    model: str
    speaker: str
    request_ids: list[str] = field(default_factory=list)


def upload_type(content_type: str | None) -> str:
    """The audio type Sarvam accepts. Browsers label recordings with codec parameters (Chrome's MediaRecorder:
    "audio/webm;codecs=opus"), which Sarvam rejects with HTTP 400 "Invalid file type"; the bare type is accepted
    (verified live 2026-12-10)."""
    bare = (content_type or "").split(";", 1)[0].strip().lower()
    return bare or "application/octet-stream"


def split_for_tts(text: str, limit: int = TTS_MAX_CHARS) -> list[str]:
    """Split at sentence ends so each request stays within Sarvam's character limit."""
    text = text.strip()
    if len(text) <= limit:
        return [text] if text else []
    chunks, cur = [], ""
    for sentence in re.split(r"(?<=[.!?।])\s+", text):
        while len(sentence) > limit:  # one very long sentence: hard split
            chunks.append(sentence[:limit])
            sentence = sentence[limit:]
        if cur and len(cur) + 1 + len(sentence) > limit:
            chunks.append(cur)
            cur = sentence
        else:
            cur = f"{cur} {sentence}".strip()
    if cur:
        chunks.append(cur)
    return chunks


class SarvamClient:
    def __init__(self, settings: Settings, http: httpx2.Client | None = None):
        if settings.sarvam_api_key is None:
            raise ValueError("SARVAM_API_KEY is not set")
        self._key = settings.sarvam_api_key
        self.base = settings.sarvam_base_url.rstrip("/")
        self.stt_model = settings.sarvam_stt_model
        self.tts_model = settings.sarvam_tts_model
        self.speaker = settings.sarvam_tts_speaker
        self.http = http or httpx2.Client(timeout=settings.sarvam_timeout_seconds)

    # ------------------------------------------------------------------ HTTP
    def _post(self, path: str, what: str, **kw) -> dict:
        headers = {"api-subscription-key": self._key.get_secret_value()}
        r = None
        for attempt in (1, 2):
            try:
                r = self.http.post(self.base + path, headers=headers, **kw)
            except httpx2.TimeoutException:
                raise VoiceProviderError(f"Sarvam {what} timed out", details={
                    "provider": "sarvam", "reason": "TIMEOUT", "retryable": True}) from None
            except httpx2.HTTPError as e:
                raise VoiceProviderError(f"Could not reach Sarvam for {what} ({type(e).__name__})", details={
                    "provider": "sarvam", "reason": "NETWORK", "retryable": True}) from None
            if r.status_code in _RETRYABLE and attempt == 1 and _sarvam_code(r) not in _NO_RETRY_CODES:
                log.warning("Sarvam %s returned HTTP %s; retrying once", what, r.status_code)
                time.sleep(0.5)
                continue
            break
        assert r is not None
        if r.status_code >= 400:
            raise _error(r, what)
        try:
            return r.json()
        except ValueError:
            raise VoiceProviderError(f"Sarvam {what} returned a response that is not JSON", details={
                "provider": "sarvam", "reason": "BAD_RESPONSE", "http_status": r.status_code}) from None

    # ------------------------------------------------------------------ STT
    def transcribe(self, audio: bytes, *, filename: str, content_type: str, mode: str,
                   language_code: str = "unknown") -> SttResult:
        data = {"model": self.stt_model, "mode": mode, "language_code": language_code}
        body = self._post("/speech-to-text", "speech recognition",
                          files={"file": (filename, audio, upload_type(content_type))}, data=data)
        prob = body.get("language_probability")
        return SttResult(transcript=str(body.get("transcript") or "").strip(), language_code=body.get("language_code"),
                         language_probability=float(prob) if prob is not None else None, model=self.stt_model,
                         mode=mode, request_id=body.get("request_id"))

    # ------------------------------------------------------------------ TTS
    def synthesize(self, text: str, language_code: str) -> TtsResult:
        if language_code not in TTS_LANGUAGES:
            raise VoiceLanguageUnsupported(f"Sarvam text-to-speech does not support {language_code}",
                                           details={"provider": "sarvam", "language_code": language_code})
        clips, ids = [], []
        for chunk in split_for_tts(text):
            body = self._post("/text-to-speech", "speech synthesis", json={
                "text": chunk, "language_code": language_code, "speaker": self.speaker, "model": self.tts_model,
                "enable_preprocessing": True})
            audios = body.get("audios") or []
            if not audios:
                raise VoiceProviderError("Sarvam speech synthesis returned no audio", details={
                    "provider": "sarvam", "reason": "BAD_RESPONSE"})
            clips.extend(audios)
            if body.get("request_id"):
                ids.append(body["request_id"])
        return TtsResult(clips=clips, mime="audio/wav", language_code=language_code, model=self.tts_model,
                         speaker=self.speaker, request_ids=ids)


def _sarvam_code(r: httpx2.Response) -> str | None:
    try:
        err = r.json().get("error") or {}
        return err.get("code")
    except (ValueError, AttributeError):
        return None


def _error(r: httpx2.Response, what: str) -> VoiceProviderError:
    code = _sarvam_code(r)
    try:
        upstream = str((r.json().get("error") or {}).get("message") or "")[:300]
    except (ValueError, AttributeError):
        upstream = ""
    status = r.status_code
    if status == 403:
        reason, msg = "AUTH", "Sarvam rejected the API key (HTTP 403). Check SARVAM_API_KEY in .env."
    elif status == 402:
        reason, msg = "QUOTA", "Sarvam credits are exhausted (HTTP 402)."
    elif status == 429:
        reason, msg = "RATE_LIMIT", "Sarvam rate limit reached (HTTP 429). Try again shortly."
    elif status in (400, 422):
        reason, msg = "BAD_REQUEST", f"Sarvam could not process the {what} request (HTTP {status})."
    else:
        reason, msg = "UPSTREAM", f"Sarvam {what} failed (HTTP {status})."
    log.warning("Sarvam %s failed: HTTP %s %s", what, status, code)
    return VoiceProviderError(msg, details={"provider": "sarvam", "reason": reason, "http_status": status,
                                            "sarvam_code": code, "sarvam_message": upstream or None,
                                            "retryable": status in _RETRYABLE and code not in _NO_RETRY_CODES})
