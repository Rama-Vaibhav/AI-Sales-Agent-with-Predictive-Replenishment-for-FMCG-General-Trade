"""Live Sarvam check (costs API credit). Not part of the default run: `uv run pytest -m voice_live`.

Skipped when SARVAM_API_KEY is not set. Round trip: speak a Hindi sentence with TTS, then transcribe that audio.
"""
from __future__ import annotations

import base64

import pytest

from app.config import Settings
from app.voice.sarvam import SarvamClient

pytestmark = pytest.mark.voice_live


@pytest.fixture(scope="module")
def sarvam():
    settings = Settings()
    if settings.sarvam_api_key is None:
        pytest.skip("SARVAM_API_KEY is not set")
    return SarvamClient(settings)


def test_tts_then_stt_round_trip(sarvam):
    tts = sarvam.synthesize("नमस्ते, क्या मेरी बात दुकान के मालिक से हो रही है?", "hi-IN")
    audio = base64.b64decode(tts.clips[0])
    assert audio[:4] == b"RIFF" and len(audio) > 1000
    stt = sarvam.transcribe(audio, filename="roundtrip.wav", content_type="audio/wav", mode="transcribe")
    assert stt.transcript and stt.language_code == "hi-IN"
    translit = sarvam.transcribe(audio, filename="roundtrip.wav", content_type="audio/wav", mode="translit")
    assert translit.transcript.isascii()  # the rule-based engine relies on romanised output


SENTENCES = {  # sarvam code: (sentence in the language's own script, expected script of the transcript)
    "en-IN": ("Hello, am I speaking with the owner of the shop?", None),
    "hi-IN": ("नमस्ते, क्या मेरी बात दुकान के मालिक से हो रही है?", "hi"),
    "mr-IN": ("नमस्कार, मी दुकानाच्या मालकांशी बोलत आहे का?", "hi"),
    "ta-IN": ("வணக்கம், நான் கடை உரிமையாளரிடம் பேசுகிறேனா?", "ta"),
    "te-IN": ("నమస్కారం, నేను షాపు యజమానితో మాట్లాడుతున్నానా?", "te"),
    "kn-IN": ("ನಮಸ್ಕಾರ, ನಾನು ಅಂಗಡಿ ಮಾಲೀಕರ ಜೊತೆ ಮಾತನಾಡುತ್ತಿದ್ದೇನೆಯೇ?", "kn"),
    "ml-IN": ("നമസ്കാരം, ഞാൻ കടയുടമയോടാണോ സംസാരിക്കുന്നത്?", "ml"),
    "bn-IN": ("নমস্কার, আমি কি দোকানের মালিকের সাথে কথা বলছি?", "bn"),
    "gu-IN": ("નમસ્તે, શું હું દુકાનના માલિક સાથે વાત કરી રહ્યો છું?", "gu"),
    "od-IN": ("ନମସ୍କାର, ମୁଁ କଣ ଦୋକାନ ମାଲିକଙ୍କ ସହ କଥା ହେଉଛି?", "or"),
}


@pytest.mark.parametrize("code", list(SENTENCES))
def test_round_trip_in_every_language(sarvam, code):
    """Speak a sentence in the language, transcribe it back without saying which language it is."""
    from app.conversation.language import script_language
    sentence, script = SENTENCES[code]
    audio = base64.b64decode(sarvam.synthesize(sentence, code).clips[0])
    assert audio[:4] == b"RIFF"
    stt = sarvam.transcribe(audio, filename="rt.wav", content_type="audio/wav", mode="transcribe")
    assert stt.transcript, code
    assert stt.language_code == code, (code, stt.language_code, stt.transcript)
    assert script_language(stt.transcript) == script, (code, stt.transcript)


def test_assamese_has_no_voice_and_says_so(sarvam):
    from app.voice.sarvam import VoiceLanguageUnsupported
    with pytest.raises(VoiceLanguageUnsupported):
        sarvam.synthesize("নমস্কাৰ, মই দোকানৰ গৰাকীৰ সৈতে কথা পাতিছোঁ নেকি?", "as-IN")
