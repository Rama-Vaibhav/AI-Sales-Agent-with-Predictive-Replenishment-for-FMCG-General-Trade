"""Voice endpoints: capability matrix, a spoken retailer turn (STT -> conversation -> TTS), and speech for any
agent message (e.g. the opening line, or a replay).

A failed speech-recognition request changes nothing in the call (the retailer can repeat or type). A failed speech
synthesis still returns the agent's reply as text, with the error, so the call carries on.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.conversation.orchestrator import Orchestrator
from app.core.errors import DomainError, NotFoundError, ValidationFailed
from app.db.models import ConversationMessage
from app.voice.service import VoiceService, internal_language

router = APIRouter(tags=["voice"])


class AudioTooLarge(DomainError):
    status_code = 413
    code = "AUDIO_TOO_LARGE"


def get_voice(request: Request) -> VoiceService:
    return request.app.state.voice


def get_orchestrator(request: Request) -> Orchestrator:
    return request.app.state.orchestrator


@router.get("/voice/capabilities")
def capabilities(voice: VoiceService = Depends(get_voice)):
    """Which voice path is active and what each workbook language gets for speech in and out."""
    return voice.capabilities()


@router.post("/calls/{call_id}/audio")
def spoken_turn(call_id: str, file: UploadFile = File(...), speak_reply: bool = Form(True),
                voice: VoiceService = Depends(get_voice), orch: Orchestrator = Depends(get_orchestrator)):
    """The retailer's recorded speech for one turn (needs Sarvam). Returns the transcript, the updated call and,
    unless speak_reply is false, the agent's reply as audio."""
    voice._require()
    engine = orch.check_can_take_message(call_id)
    limit = int(voice.settings.voice_max_upload_mb * 1024 * 1024)
    audio = file.file.read(limit + 1)
    if len(audio) > limit:
        raise AudioTooLarge(f"Audio is larger than {voice.settings.voice_max_upload_mb:g} MB",
                            details={"limit_bytes": limit})
    if not audio:
        raise ValidationFailed("The audio upload is empty")
    stt = voice.transcribe(audio, filename=file.filename or "speech.webm", content_type=file.content_type or "",
                           engine=engine)
    heard = bool(stt.transcript.strip())
    if heard:
        view = orch.handle_message(call_id, stt.transcript, stt_language=internal_language(stt.language_code))
    else:
        view = orch.handle_message(call_id, "", no_speech=True)
    speech, speech_error = None, None
    agent = next((m for m in reversed(view["messages"]) if m["role"] == "agent"), None)
    if speak_reply and agent is not None:
        try:
            speech = voice.speak(agent["id"], agent["text"], agent["language"])
        except DomainError as e:
            speech_error = {"code": e.code, "message": e.message, "details": e.details}
    return {
        "stt": {"provider": "sarvam", "model": stt.model, "mode": stt.mode, "transcript": stt.transcript,
                "heard": heard, "language_code": stt.language_code,
                "language_probability": stt.language_probability, "confidence": None,
                "confidence_note": "Sarvam returns no transcript confidence"},
        "call": view,
        "speech": speech,
        "speech_error": speech_error,
    }


@router.post("/calls/{call_id}/messages/{message_id}/speech")
def message_speech(call_id: str, message_id: int, db: Session = Depends(get_db),
                   voice: VoiceService = Depends(get_voice)):
    """Speech for one agent message, in that message's language (cached per message)."""
    m = db.get(ConversationMessage, message_id)
    if m is None or m.call_id != call_id or m.role != "agent":
        raise NotFoundError(f"No agent message {message_id} in call {call_id}")
    return voice.speak(m.id, m.text or "", m.language)
