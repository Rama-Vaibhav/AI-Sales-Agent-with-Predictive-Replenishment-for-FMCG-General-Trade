"""Voice service: which voice path is active, the per-language capability matrix, STT and TTS with a small cache."""
from __future__ import annotations

from collections import OrderedDict
from threading import Lock

from app.config import Settings
from app.conversation.language import LANGUAGE_NAMES
from app.core.errors import ConflictError

from .sarvam import (
    FROM_SARVAM,
    STT_LANGUAGES,
    TO_SARVAM,
    TTS_LANGUAGES,
    SarvamClient,
    SttResult,
    TtsResult,
    VoiceLanguageUnsupported,
)

TTS_CACHE_SIZE = 128
# What the transcript should look like for each conversation engine (Sarvam STT `mode`):
# the rule-based engine understands romanised Hindi and English; the AI engines read every script, and code-mixed text keeps
# English product names ("Parachute 500 ml") in Latin script, which is what catalogue search matches.
STT_MODE = {"rule_based": "translit", "anthropic": "codemix", "gemini": "codemix"}


class VoiceNotConfigured(ConflictError):
    code = "VOICE_NOT_CONFIGURED"


class VoiceService:
    def __init__(self, settings: Settings, client: SarvamClient | None = None):
        self.settings = settings
        status = settings.provider_status()["voice"]
        self.configured = status["configured"]
        self.effective = status["effective"]
        self.fallback_reason = status["fallback_reason"]
        self.sarvam = client
        if self.sarvam is None and self.effective == "sarvam":
            self.sarvam = SarvamClient(settings)
        self._cache: OrderedDict[tuple, TtsResult] = OrderedDict()
        self._lock = Lock()

    @property
    def server_voice(self) -> bool:
        return self.effective == "sarvam" and self.sarvam is not None

    # ------------------------------------------------------------------ capabilities
    def capabilities(self) -> dict:
        langs = []
        for code, name in LANGUAGE_NAMES.items():
            bcp = TO_SARVAM.get(code)
            stt = bcp in STT_LANGUAGES
            tts = bcp in TTS_LANGUAGES
            if self.effective == "sarvam":
                speech_in, speech_out = ("sarvam" if stt else "text"), ("sarvam" if tts else "text")
            elif self.effective == "browser":
                speech_in = speech_out = "browser"  # decided in the browser: Web Speech support varies by language
            else:
                speech_in = speech_out = "text"
            langs.append({"code": code, "name": name, "sarvam_code": bcp, "sarvam_stt": stt, "sarvam_tts": tts,
                          "speech_in": speech_in, "speech_out": speech_out})
        notes = [
            "All calls are simulated in the browser; no phone call is placed.",
            "Typed text works in every mode and for every language.",
        ]
        if self.effective == "sarvam":
            notes += [
                "Sarvam speech recognition returns no transcript confidence score; an empty transcript is treated "
                "as 'not heard' and the agent asks the retailer to repeat.",
                "Sarvam text-to-speech does not cover Assamese: Assamese replies are shown as text.",
                "Speech clips should stay under about 30 seconds (Sarvam's synchronous API).",
            ]
        elif self.effective == "browser":
            notes.append("Browser speech (Web Speech API) support depends on the browser and OS; Chrome sends audio "
                         "to Google's service. The page checks each language before offering the microphone.")
        return {
            "provider": {"configured": self.configured, "effective": self.effective,
                         "fallback_reason": self.fallback_reason,
                         "stt_model": self.sarvam.stt_model if self.server_voice else None,
                         "tts_model": self.sarvam.tts_model if self.server_voice else None,
                         "tts_speaker": self.sarvam.speaker if self.server_voice else None},
            "max_upload_mb": self.settings.voice_max_upload_mb,
            "languages": langs,
            "notes": notes,
        }

    # ------------------------------------------------------------------ STT / TTS
    def _require(self) -> SarvamClient:
        if not self.server_voice:
            raise VoiceNotConfigured(
                "Server-side voice needs SARVAM_API_KEY (and VOICE_PROVIDER=sarvam). Use browser voice or type the "
                "message instead.", details={"effective_voice_provider": self.effective,
                                             "fallback_reason": self.fallback_reason})
        return self.sarvam

    def transcribe(self, audio: bytes, *, filename: str, content_type: str, engine: str,
                   language_code: str = "unknown") -> SttResult:
        """`language_code` "unknown" lets Sarvam detect the language; a Sarvam code (e.g. "ta-IN") forces it."""
        language_code = normalise_stt_language(language_code)
        return self._require().transcribe(audio, filename=filename, content_type=content_type,
                                          mode=STT_MODE.get(engine, "codemix"), language_code=language_code)

    def speak(self, message_id: int, text: str, language: str | None) -> dict:
        client = self._require()
        bcp = TO_SARVAM.get(language or "en", "en-IN")
        if bcp not in TTS_LANGUAGES:
            raise VoiceLanguageUnsupported(
                f"Sarvam text-to-speech does not support {LANGUAGE_NAMES.get(language or '', language)}; the reply "
                f"is shown as text.", details={"language": language, "sarvam_code": bcp})
        key = (message_id, client.tts_model, client.speaker)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
        from_cache = cached is not None
        if cached is None:
            cached = client.synthesize(text, bcp)
            with self._lock:
                self._cache[key] = cached
                while len(self._cache) > TTS_CACHE_SIZE:
                    self._cache.popitem(last=False)
        return {"message_id": message_id, "mime": cached.mime, "clips": cached.clips, "language": language,
                "sarvam_code": cached.language_code, "model": cached.model, "speaker": cached.speaker,
                "cached": from_cache}


def normalise_stt_language(code: str | None) -> str:
    """"unknown" (auto-detect) or a Sarvam STT language code, matched without regard to case."""
    requested = (code or "unknown").strip()
    if requested.lower() == "unknown":
        return "unknown"
    match = {c.lower(): c for c in STT_LANGUAGES}.get(requested.lower())
    if match is None:
        raise VoiceLanguageUnsupported(f"Sarvam speech recognition does not support {requested}",
                                       details={"language_code": requested})
    return match


def internal_language(sarvam_code: str | None) -> str | None:
    return FROM_SARVAM.get(sarvam_code or "")
