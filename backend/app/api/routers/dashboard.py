"""Live agent dashboard: what the single-screen test console needs that the other pages don't.

  GET  /dashboard/retailers                 every retailer with its calling window, language, voice support,
                                            next best action and whether a call may start at the business time now
  GET  /dashboard/scenarios                 the workbook's Call_Scenarios, each with a sample retailer line
  POST /dashboard/retailers/{id}/reset      end any live call and wipe the retailer's test activity
  GET  /calls/{call_id}/audit               the audit trail of one call
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_cfg, get_db, get_settings
from app.config import IntelligenceConfig, Settings
from app.conversation.language import code_for, name_of
from app.core.clock import BusinessClock
from app.core.errors import NotFoundError
from app.db.models import AuditLog, CallScenario, CallSession, NextBestAction, Retailer
from app.domain.enums import Actor, CallState, NbaStatus, RunTrigger
from app.intelligence import manager
from app.intelligence.nba import dial_eligibility
from app.intelligence.nba_runs import build_nba_inputs
from app.services.demo_reset import reset_retailer_activity
from app.voice.sarvam import STT_LANGUAGES, TO_SARVAM, TTS_LANGUAGES

router = APIRouter(tags=["dashboard"])

# One retailer line per workbook scenario, taken from the scripted scenario tests (backend/tests/
# test_conversation_scenarios.py). Most need the identity line first ("haan ji, main hi bol raha hoon").
SAMPLE_LINES = {
    "CS01": "Parachute 500 ml ka stock kam hai, 10 piece bhej do",
    "CS02": "main busy hoon, 5 baje ke baad call karna",
    "CS03": "Parachute coconut oil 1 litre 5 piece bhej do",
    "CS04": "nahi, 15 kar do",
    "CS05": "Can we continue in English please?",
    "CS06": "pichhle order mein quantity kam aayi thi, 10 ki jagah 6 hi mile",
    "CS07": "Parachute coconut oil 200ml 2 boxes bhej do",
    "CS08": "10% discount do na, warna nahi lunga",
    "CS09": "not interested, I don't want anything today",
    "CS10": "I want to talk to a real person, not a machine",
    "CS11": "Livon Serum 100 ml, pichhli baar se thoda zyada bhej dena",
    "CS12": "Parachute small bottle chahiye 6",
    "CS13": "Parachute coconut oil 1 litre 20 piece",
    "CS14": "Parachute Hair Cream 100 g 3 piece",
    "CS15": "sorry, wrong number, this is not a shop",
    "CS16": "please don't call me again",
    "CS17": "no, Nihar should be 6 not 4",
    "CS18": "woh... kuch... haan... pata nahi",
    "CS19": "abhi stock full hai, lekin competitor wale 10% scheme de rahe hain",
}
IDENTITY_LINE = "haan ji, main hi bol raha hoon"


@router.get("/dashboard/retailers")
def dashboard_retailers(db: Session = Depends(get_db), settings: Settings = Depends(get_settings),
                        cfg: IntelligenceConfig = Depends(get_cfg)):
    clock = BusinessClock(settings, db).state()
    manager.ensure_current(db, clock, cfg)
    inputs, _, _ = build_nba_inputs(db, clock, cfg)
    by_id = {i.retailer_id: i for i in inputs}
    nbas = {n.retailer_id: n for n in db.scalars(select(NextBestAction).where(
        NextBestAction.status == NbaStatus.CURRENT))}
    live = {c.retailer_id: c.call_id for c in db.scalars(select(CallSession).where(
        CallSession.state.not_in([CallState.CALL_COMPLETED, CallState.CALL_FAILED])))}
    out = []
    for r in db.scalars(select(Retailer).order_by(Retailer.retailer_id)):
        p = r.preferences
        lang = code_for(p.preferred_language if p else r.preferred_language)
        sarvam = TO_SARVAM.get(lang, "en-IN")
        inp = by_id.get(r.retailer_id)
        reasons = dial_eligibility(inp, clock.now, cfg) if inp else [{"code": "NO_DATA", "message": "No data"}]
        n = nbas.get(r.retailer_id)
        urgency = ((n.score_breakdown or {}).get("urgency") or {}).get("value") if n else None
        out.append({
            "retailer_id": r.retailer_id, "name": r.name, "city": r.city, "state": r.state, "segment": r.segment,
            "outlet_type": r.outlet_type, "distributor_id": r.distributor_id,
            "language": lang, "language_name": name_of(lang), "sarvam_code": sarvam,
            "stt_available": sarvam in STT_LANGUAGES, "tts_available": sarvam in TTS_LANGUAGES,
            "window": p.calling_window_text if p else None,
            "window_start": p.window_start.strftime("%H:%M") if p else None,
            "window_end": p.window_end.strftime("%H:%M") if p else None,
            "eligible": not reasons, "blocked_reasons": reasons,
            "nba": {"action": n.action.value, "priority_score": n.priority_score, "tier": n.priority_tier,
                    "urgency": urgency, "explanation": n.explanation} if n else None,
            "live_call_id": live.get(r.retailer_id),
        })
    return {"clock": clock.as_dict(), "retailers": out}


@router.get("/dashboard/scenarios")
def dashboard_scenarios(db: Session = Depends(get_db)):
    rows = db.scalars(select(CallScenario).order_by(CallScenario.scenario_id))
    return {"identity_line": IDENTITY_LINE,
            "scenarios": [{"scenario_id": c.scenario_id, "name": c.name, "setup": c.setup,
                           "expected_behaviour": c.expected_behaviour, "pass_criteria": c.pass_criteria,
                           "sample_line": SAMPLE_LINES.get(c.scenario_id)} for c in rows]}


@router.post("/dashboard/retailers/{retailer_id}/reset")
def reset_retailer(retailer_id: str, request: Request, db: Session = Depends(get_db),
                   settings: Settings = Depends(get_settings), cfg: IntelligenceConfig = Depends(get_cfg)):
    """End any live call with the retailer, then delete its test activity and recompute predictions and the next
    best action, so the shop can be called again straight away. Workbook data is never changed."""
    if db.get(Retailer, retailer_id) is None:
        raise NotFoundError(f"Retailer {retailer_id} not found")
    orch = request.app.state.orchestrator
    live = list(db.scalars(select(CallSession.call_id).where(
        CallSession.retailer_id == retailer_id,
        CallSession.state.not_in([CallState.CALL_COMPLETED, CallState.CALL_FAILED]))))
    db.rollback()  # end this read before end_call writes in its own session (SQLite allows one writer)
    for call_id in live:
        orch.end_call(call_id, reason="ended by operator (reset)")
    deleted = reset_retailer_activity(db, retailer_id)
    db.commit()
    clock = BusinessClock(settings, db).state()
    # stock and purchase history changed, so predictions and every next best action are recomputed
    manager.refresh(db, clock, cfg, trigger=RunTrigger.MANUAL, actor=Actor.OPERATOR)
    return {"retailer_id": retailer_id, "deleted": deleted}


@router.get("/calls/{call_id}/audit")
def call_audit(call_id: str, db: Session = Depends(get_db)):
    if db.get(CallSession, call_id) is None:
        raise NotFoundError(f"Call {call_id} not found")
    rows = db.scalars(select(AuditLog).where(AuditLog.call_id == call_id).order_by(AuditLog.id))
    return [{"id": a.id, "at": a.at.isoformat(), "actor": a.actor.value, "action": a.action,
             "entity_type": a.entity_type, "entity_id": a.entity_id, "payload": a.payload} for a in rows]

