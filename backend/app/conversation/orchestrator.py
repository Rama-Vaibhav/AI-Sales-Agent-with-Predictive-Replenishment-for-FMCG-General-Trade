"""Call orchestrator: owns every turn of a (simulated) call.

start   re-checks dial eligibility (DNC, complaint, escalation, attempt limits, calling window) and refuses with
        409 + reasons if it fails; freezes the call context; marks the next best action CONSUMED.
turn    stores the retailer message (language detected per turn), runs the engine through the tool gateway,
        runs the output guards again as a backstop, stores the agent message, tracks the read-back.
end     abandons any unconfirmed draft (G-CLOSE), records the outcome and re-runs the next best action for the
        retailer (callbacks, declines, DNC and complaints change what happens next).

Telephony is simulated: no phone number is dialled.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from datetime import timedelta

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.config import IntelligenceConfig, Settings
from app.core.audit import audit
from app.core.clock import BusinessClock, ClockState
from app.core.errors import NotEligible, NotFoundError, StateConflict, ValidationFailed
from app.db.models import CallSession, CallStateTransition, ConversationMessage, NextBestAction, Order, OrderDraft, Retailer
from app.db.types import utcnow
from app.domain.enums import Actor, CallOutcome, CallState, NbaStatus, RunTrigger
from app.intelligence import manager
from app.intelligence.nba import dial_eligibility
from app.intelligence.nba_runs import build_nba_inputs
from app.services import exceptions as exc_svc
from app.services import orders as order_svc
from app.services.dnc import effective_dnc

from . import state_machine as sm
from .context import build_call_context
from .guards import fidelity_guard, GuardResult
from .language import code_for, resolve_language, rule_based_reply_language
from .providers.base import ConversationProvider, TurnInput, TurnResult, check_reply, guard_context
from .providers.claude import safe_template
from .providers.rule_based import RuleBasedProvider
from .templates import render
from .tools import Gateway

NO_SPEECH_MARKER = "[no speech recognised]"
MODE_BADGES = {"rule_based": "RULE-BASED MODE", "gemini": "AI MODE (Gemini)", "anthropic": "AI MODE (Claude)"}
log = logging.getLogger("app.conversation")
S = CallState
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock(call_id: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(call_id, threading.Lock())


_STATE_OUTCOME = {S.DNC_REQUESTED: CallOutcome.DNC, S.ESCALATION_REQUESTED: CallOutcome.ESCALATED,
                  S.CALLBACK_REQUESTED: CallOutcome.CALLBACK, S.DECLINED: CallOutcome.DECLINED,
                  S.COMPLAINT_RECORDED: CallOutcome.COMPLAINT}


def _tools_active(state: str | None) -> int | None:
    """How many tools the engine may call in `state` (0 once the call has ended)."""
    if not state:
        return None
    st = CallState(state)
    return 0 if st in sm.TERMINAL else len(sm.allowed_tools(st))


def _ms_since(t0: float) -> int:
    return int(round((time.perf_counter() - t0) * 1000))


def derive_outcome(call: CallSession, hint: str | None) -> CallOutcome:
    sd = call.session_data or {}
    state = CallState(call.state)
    if sd.get("orders"):
        return CallOutcome.ORDER_PLACED
    if state == S.DNC_REQUESTED or hint == "DNC":
        return CallOutcome.DNC
    if hint in ("WRONG_PERSON", "UNVERIFIED"):
        return CallOutcome(hint)
    if state in _STATE_OUTCOME:
        return _STATE_OUTCOME[state]
    if hint in ("DISCONNECTED", "FAILED", "NO_ANSWER", "BUSY"):
        return CallOutcome(hint)
    if state in sm.PRE_VERIFICATION:
        return CallOutcome.UNVERIFIED
    if hint and hint in CallOutcome.__members__ and hint != "ORDER_PLACED":
        return CallOutcome(hint)
    return CallOutcome.NO_ORDER


class Orchestrator:
    def __init__(self, settings: Settings, cfg: IntelligenceConfig, engine: Engine,
                 session_factory: sessionmaker, providers: dict[str, ConversationProvider] | None = None):
        self.settings = settings
        self.cfg = cfg
        self.engine = engine
        self.sf = session_factory
        self.providers: dict[str, ConversationProvider] = providers or {}
        self.providers.setdefault("rule_based", RuleBasedProvider())
        if "gemini" not in self.providers and settings.gemini_api_key is not None:
            from .providers.gemini import GeminiProvider
            self.providers["gemini"] = GeminiProvider(settings)
        if "anthropic" not in self.providers and settings.anthropic_api_key is not None:
            from .providers.claude import ClaudeProvider
            self.providers["anthropic"] = ClaudeProvider(settings)

    # ------------------------------------------------------------------ helpers
    def _clock(self, s: Session) -> ClockState:
        return BusinessClock(self.settings, s).state()

    def _provider(self, call: CallSession) -> ConversationProvider:
        p = self.providers.get(call.llm_provider or "rule_based")
        if p is None:  # configured but unavailable: fall back visibly
            call.llm_provider = "rule_based"
            return self.providers["rule_based"]
        return p

    @staticmethod
    def _add_message(s: Session, call: CallSession, **kw) -> ConversationMessage:
        seq = (s.scalar(select(func.max(ConversationMessage.seq)).where(
            ConversationMessage.call_id == call.call_id)) or 0) + 1
        m = ConversationMessage(call_id=call.call_id, seq=seq, **kw)
        s.add(m)
        s.flush()
        return m

    def _get(self, s: Session, call_id: str) -> CallSession:
        call = s.get(CallSession, call_id)
        if call is None:
            raise NotFoundError(f"Call {call_id} not found")
        return call

    # ------------------------------------------------------------------ start
    def start_call(self, retailer_id: str, *, nba_id: int | None = None, auto_answer: bool = True,
                   initiated_by: str = "operator") -> dict:
        with self.sf() as s:
            clock = self._clock(s)
            r = s.get(Retailer, retailer_id)
            if r is None:
                raise NotFoundError(f"Retailer {retailer_id} not found")
            active = s.scalars(select(CallSession).where(
                CallSession.retailer_id == retailer_id,
                CallSession.state.not_in([S.CALL_COMPLETED, S.CALL_FAILED]))).first()
            if active is not None:
                raise StateConflict(f"A call with {retailer_id} is already in progress", details={"call_id": active.call_id})
            manager.ensure_current(s, clock, self.cfg)
            inputs, _, _ = build_nba_inputs(s, clock, self.cfg)
            inp = next(i for i in inputs if i.retailer_id == retailer_id)
            reasons = dial_eligibility(inp, clock.now, self.cfg)
            if reasons:
                audit(s, actor=Actor.SYSTEM, action="CALL_BLOCKED", entity_type="retailer", entity_id=retailer_id,
                      payload={"reasons": reasons})
                s.commit()
                raise NotEligible(f"{retailer_id} cannot be called now: " + "; ".join(x["message"] for x in reasons),
                                  details={"reasons": reasons})
            nba = None
            if nba_id is not None:
                nba = s.get(NextBestAction, nba_id)
                if nba is None or nba.retailer_id != retailer_id:
                    raise ValidationFailed("nba_id does not belong to this retailer")
            else:
                nba = s.scalars(select(NextBestAction).where(NextBestAction.retailer_id == retailer_id,
                                                             NextBestAction.status == NbaStatus.CURRENT)).first()
            ctx = build_call_context(s, clock, self.cfg, retailer_id, nba)
            status = self.settings.provider_status()
            provider = status["llm"]["effective"]
            if provider not in self.providers:
                provider = "rule_based"
            lang = code_for(r.preferences.preferred_language if r.preferences else r.preferred_language)
            call = CallSession(call_id=str(uuid.uuid4()), retailer_id=retailer_id, nba_id=nba.id if nba else None,
                               initiated_by=initiated_by, started_at=utcnow(), business_started_at=clock.now,
                               state=S.IDLE, language_initial=lang, language_current=lang, context_snapshot=ctx,
                               session_data={}, llm_provider=provider, voice_provider=status["voice"]["effective"])
            s.add(call)
            s.flush()
            sm.transition(s, call, S.CALL_INITIATED, "dial (simulated; no real phone call)")
            if nba is not None and nba.status == NbaStatus.CURRENT:
                nba.status = NbaStatus.CONSUMED
            audit(s, actor=Actor.OPERATOR, action="CALL_STARTED", entity_type="call", entity_id=call.call_id,
                  call_id=call.call_id, payload={"retailer_id": retailer_id, "nba_id": call.nba_id,
                                                 "llm_provider": provider, "simulated": True})
            s.commit()
            call_id = call.call_id
            if auto_answer:
                self._answer(s, call, clock)
            return self.view(s, self._get(s, call_id))

    def _answer(self, s: Session, call: CallSession, clock: ClockState) -> None:
        sm.transition(s, call, S.RETAILER_IDENTIFICATION, "answered (simulated)")
        s.commit()
        gw = Gateway(s, self.engine, clock, self.cfg, call, None, actor=self._actor(call))
        provider = self._provider(call)
        t0 = time.perf_counter()
        result = provider.run_turn(TurnInput(call=call, gateway=gw, retailer_text=None,
                                             retailer_language=call.language_initial, event="CALL_ANSWERED"))
        self._finish_turn(s, gw, None, result, clock, llm_ms=_ms_since(t0))

    @staticmethod
    def _actor(call: CallSession) -> Actor:
        return Actor.LLM if call.llm_provider in ("anthropic", "gemini") else Actor.AGENT

    def simulate_outcome(self, call_id: str, outcome: str) -> dict:
        outcome = outcome.lower()
        if outcome not in ("answered", "no_answer", "busy", "failed"):
            raise ValidationFailed("outcome must be answered, no_answer, busy or failed")
        with _lock(call_id), self.sf() as s:
            clock = self._clock(s)
            call = self._get(s, call_id)
            if CallState(call.state) != S.CALL_INITIATED:
                raise StateConflict("Only a ringing call (CALL_INITIATED) can be given a simulated outcome",
                                    details={"state": call.state.value if hasattr(call.state, "value") else call.state})
            if outcome == "answered":
                self._answer(s, call, clock)
            else:
                hint = {"no_answer": "NO_ANSWER", "busy": "BUSY", "failed": "FAILED"}[outcome]
                self._end(s, call, clock, hint=hint, reason=f"simulated {outcome}", failed=True)
            return self.view(s, self._get(s, call_id))

    # ------------------------------------------------------------------ turns
    def check_can_take_message(self, call_id: str) -> str:
        """Raise if the call cannot take a retailer turn now; return its conversation engine. Lets the voice route
        refuse before spending speech-recognition credit."""
        with self.sf() as s:
            call = self._get(s, call_id)
            state = CallState(call.state)
            if state in sm.TERMINAL:
                raise StateConflict("The call has ended", details={"state": state.value})
            if state == S.CALL_INITIATED:
                raise StateConflict("The call has not been answered yet (use simulate-outcome)")
            return self._provider(call).name

    def handle_message(self, call_id: str, text: str, *, stt_confidence: float | None = None,
                       stt_language: str | None = None, no_speech: bool = False,
                       input_meta: dict | None = None) -> dict:
        """One retailer turn. `stt_language` is the language speech recognition detected (internal code).
        `no_speech`: the recogniser heard nothing; the turn is recorded with a marker, at confidence 0, so the
        engine asks the retailer to repeat (it never guesses). `input_meta` (how the words arrived: typed or
        spoken, speech-recognition timing and detected language) is stored on the retailer message for the
        dashboard."""
        if no_speech:
            text, stt_confidence = NO_SPEECH_MARKER, 0.0
        if not text or not text.strip():
            raise ValidationFailed("Message text is empty")
        if stt_confidence is not None and not 0.0 <= stt_confidence <= 1.0:
            raise ValidationFailed("stt_confidence must be between 0 and 1")
        with _lock(call_id), self.sf() as s:
            clock = self._clock(s)
            call = self._get(s, call_id)
            state = CallState(call.state)
            if state in sm.TERMINAL:
                raise StateConflict("The call has ended", details={"state": state.value})
            if state == S.CALL_INITIATED:
                raise StateConflict("The call has not been answered yet (use simulate-outcome)")
            if no_speech:
                lang = call.language_current or call.language_initial or "en"
            else:
                lang = resolve_language(text, call_language=call.language_current, stt_language=stt_language)
            msg = self._add_message(s, call, role="retailer", text=text.strip(), language=lang,
                                    stt_confidence=stt_confidence, state_before=state.value,
                                    tool_result=dict(input_meta) if input_meta else {"input": "text"})
            if state == S.RETAILER_IDENTIFICATION:
                sm.transition(s, call, S.RETAILER_VERIFICATION, "retailer replied")
            s.commit()
            gw = Gateway(s, self.engine, clock, self.cfg, call, msg, actor=self._actor(call))
            dnc = effective_dnc(s, call.retailer_id)
            t0 = time.perf_counter()
            if dnc.is_dnc and CallState(call.state) != S.DNC_REQUESTED:
                # DNC set elsewhere during the call (e.g. by an operator): stop at once, politely
                say, gloss = render("dnc_active", rule_based_reply_language(lang))
                result = TurnResult(say=say, language=rule_based_reply_language(lang), english_gloss=gloss,
                                    retailer_intent="DO_NOT_CALL", used_template=True)
                gw.put(pending_completion="DNC")
            else:
                result = self._provider(call).run_turn(TurnInput(call=call, gateway=gw, retailer_text=text.strip(),
                                                                 retailer_language=lang,
                                                                 stt_confidence=stt_confidence))
            self._finish_turn(s, gw, msg, result, clock, llm_ms=_ms_since(t0))
            return self.view(s, self._get(s, call_id))

    def _finish_turn(self, s: Session, gw: Gateway, msg: ConversationMessage | None, result: TurnResult,
                     clock: ClockState, *, llm_ms: int | None = None) -> None:
        call = gw.call
        # backstop: guards run on every reply, whatever the engine already did
        g = check_reply(gw, result.say)
        if not g.ok:
            audit(s, actor=Actor.SYSTEM, action="GUARD_TRIPPED", entity_type="call", entity_id=call.call_id,
                  call_id=call.call_id, payload={"where": "final", "trips": g.trips, "engine": call.llm_provider})
            say, gloss, lang = safe_template(gw, g, rule_based_reply_language(result.language or "en"))
            result.say, result.english_gloss, result.language = say, gloss, lang
            result.used_template = True
            result.guard_trips = list(result.guard_trips) + g.trips
        failed_call = False
        if result.failed:
            call.llm_failure_count = (call.llm_failure_count or 0) + 1
            audit(s, actor=Actor.SYSTEM, action="LLM_TURN_FAILED", entity_type="call", entity_id=call.call_id,
                  call_id=call.call_id, payload={"reason": result.failure_reason, "count": call.llm_failure_count})
            if call.llm_failure_count >= 2:
                failed_call = True
                lang = rule_based_reply_language(result.language or "en")
                result.say, result.english_gloss = render("technical_failure", lang)
                result.language = lang
        else:
            call.llm_failure_count = 0
        agent = self._add_message(
            s, call, role="agent", text=result.say, language=result.language, english_gloss=result.english_gloss,
            state_before=msg.state_before if msg is not None else S.RETAILER_IDENTIFICATION.value,
            state_after=CallState(call.state).value,
            tool_result={"retailer_intent": result.retailer_intent, "engine": call.llm_provider,
                         "template": result.used_template, "guard_trips": result.guard_trips,
                         "failed": result.failed, "failure_reason": result.failure_reason,
                         "rounds": result.rounds, "usage": result.usage,
                         # wall-clock time for the engine's whole turn (model calls + tool calls + guards)
                         "timings": {"llm_ms": llm_ms}})
        if msg is not None:
            msg.english_gloss = result.retailer_english_gloss or (msg.text if msg.language == "en" else None)
        if result.language:
            call.language_current = result.language
        gw.put(last_agent_message_id=agent.id)
        summary = gw.turn.summary
        if summary and summary.get("ok"):
            fr = GuardResult()
            fidelity_guard(result.say, guard_context(gw), fr)
            if fr.ok:  # this message is the read-back of summary_version
                gw.put(summary_message_id=agent.id)
                d = s.get(OrderDraft, summary["draft_id"])
                if d is not None:
                    d.last_summary_message_id = agent.id
        s.commit()
        if failed_call:
            self._technical_failure(s, call, clock)
            return
        pending = (call.session_data or {}).get("pending_completion")
        if pending or CallState(call.state) == S.DNC_REQUESTED:
            self._end(s, call, clock, hint=pending or "DNC", reason="closed by the agent")

    def _technical_failure(self, s: Session, call: CallSession, clock: ClockState) -> None:
        try:
            exc_svc.create_callback(s, clock, retailer_id=call.retailer_id, call_id=call.call_id,
                                    requested_text="technical failure on the AI call",
                                    scheduled_for=clock.now + timedelta(hours=1),
                                    reason="Two consecutive conversation-engine failures", actor=Actor.SYSTEM)
        except Exception:  # the call still ends; the failure is logged
            log.exception("Could not create the technical-failure callback")
        self._end(s, call, clock, hint="FAILED", reason="two consecutive engine failures", failed=True)

    # ------------------------------------------------------------------ end
    def end_call(self, call_id: str, *, reason: str | None = None) -> dict:
        with _lock(call_id), self.sf() as s:
            clock = self._clock(s)
            call = self._get(s, call_id)
            if CallState(call.state) in sm.TERMINAL:
                return self.view(s, call)
            ringing = CallState(call.state) == S.CALL_INITIATED
            self._end(s, call, clock, hint="FAILED" if ringing else "DISCONNECTED",
                      reason=reason or "ended by operator", failed=ringing)
            return self.view(s, self._get(s, call_id))

    def _end(self, s: Session, call: CallSession, clock: ClockState, *, hint: str | None, reason: str,
             failed: bool = False) -> None:
        d = order_svc.open_draft_for_call(s, call.call_id)
        if d is not None:
            order_svc.abandon_draft(s, d, reason=f"call ended: {reason}")
        outcome = CallOutcome(hint) if failed and hint in ("NO_ANSWER", "BUSY", "FAILED") else derive_outcome(call, hint)
        sm.transition(s, call, S.CALL_FAILED if failed else S.CALL_COMPLETED, reason)
        call.outcome = outcome
        call.ended_at = utcnow()
        sd = dict(call.session_data or {})
        sd.pop("pending_completion", None)
        call.session_data = sd
        audit(s, actor=Actor.SYSTEM, action="CALL_ENDED", entity_type="call", entity_id=call.call_id,
              call_id=call.call_id, payload={"outcome": outcome.value, "reason": reason,
                                             "draft_abandoned": d.id if d else None})
        s.commit()
        try:  # what happens next depends on this call: callbacks, declines, DNC, complaints
            manager.refresh_nba(s, clock, self.cfg, trigger=RunTrigger.CALL_EVENT, retailer_id=call.retailer_id)
        except Exception as exc:
            log.exception("NBA refresh after call failed")
            s.rollback()
            call = s.get(CallSession, call.call_id)
            call.session_data = {**(call.session_data or {}), "nba_refresh_error": f"{type(exc).__name__}: {exc}"}
            s.commit()

    # ------------------------------------------------------------------ timings (dashboard)
    def record_timings(self, call_id: str, message_id: int, **timings: int | None) -> None:
        """Add speech timings (stt_ms, tts_ms) to an agent message, next to the engine's llm_ms. A value already
        recorded is kept: a replay from the cache is not a new synthesis."""
        with _lock(call_id), self.sf() as s:
            m = s.get(ConversationMessage, message_id)
            if m is None or m.call_id != call_id or m.role != "agent":
                return
            meta = dict(m.tool_result or {})
            t = dict(meta.get("timings") or {})
            for k, v in timings.items():
                if v is not None and t.get(k) is None:
                    t[k] = int(v)
            meta["timings"] = t
            m.tool_result = meta
            s.commit()

    def view_by_id(self, call_id: str) -> dict:
        with self.sf() as s:
            return self.view(s, self._get(s, call_id))

    # ------------------------------------------------------------------ views
    def view(self, s: Session, call: CallSession) -> dict:
        s.refresh(call)
        r = s.get(Retailer, call.retailer_id)
        msgs = s.scalars(select(ConversationMessage).where(ConversationMessage.call_id == call.call_id)
                         .order_by(ConversationMessage.seq)).all()
        transitions = s.scalars(select(CallStateTransition).where(CallStateTransition.call_id == call.call_id)
                                .order_by(CallStateTransition.id)).all()
        drafts = s.scalars(select(OrderDraft).where(OrderDraft.call_id == call.call_id)
                           .options(selectinload(OrderDraft.items)).order_by(OrderDraft.id)).all()
        orders = s.scalars(select(Order).where(Order.call_id == call.call_id).options(selectinload(Order.items))
                           .order_by(Order.confirmed_at)).all()
        sd = call.session_data or {}
        state = CallState(call.state)
        return {
            "call_id": call.call_id, "retailer_id": call.retailer_id, "retailer_name": r.name if r else None,
            "state": state.value, "outcome": call.outcome.value if call.outcome else None,
            "ended": state in sm.TERMINAL, "verified": call.verified_at is not None,
            "language_initial": call.language_initial, "language_current": call.language_current,
            "llm_provider": call.llm_provider, "voice_provider": call.voice_provider,
            "mode_badge": MODE_BADGES.get(call.llm_provider or "rule_based", "RULE-BASED MODE"),
            "simulated": True, "telephony_note": "Simulated call: no phone number is dialled.",
            "started_at": call.started_at.isoformat(), "ended_at": call.ended_at.isoformat() if call.ended_at else None,
            "business_started_at": call.business_started_at.isoformat() if call.business_started_at else None,
            "nba_id": call.nba_id, "llm_failure_count": call.llm_failure_count,
            "allowed_tools": [] if state in sm.TERMINAL else sm.allowed_tools(state),
            "context_snapshot": call.context_snapshot,
            "session": {k: sd.get(k) for k in ("summary_version", "summary_message_id", "pending_clarification",
                                               "cross_sell_offered", "cross_sell_declined", "cross_sell_done",
                                               "orders", "consecutive_unclear", "nba_refresh_error")},
            "messages": [{"id": m.id, "seq": m.seq, "role": m.role, "text": m.text, "language": m.language,
                          "english_gloss": m.english_gloss, "stt_confidence": m.stt_confidence,
                          "tool_name": m.tool_name, "tool_args": m.tool_args, "tool_result": m.tool_result,
                          "state_before": m.state_before, "state_after": m.state_after,
                          "tools_active_after": _tools_active(m.state_after),
                          "created_at": m.created_at.isoformat()} for m in msgs],
            "transitions": [{"from": t.from_state, "to": t.to_state, "trigger": t.trigger,
                             "at": t.created_at.isoformat()} for t in transitions],
            "drafts": [{"id": d.id, "status": d.status.value, "version": d.version,
                        "last_summary_version": d.last_summary_version,
                        "lines": [{"sku_id": i.sku_id, "product": order_svc.label(s.get(order_svc.Product, i.sku_id)),
                                   "quantity_units": i.quantity_units, "original_expression": i.original_expression,
                                   "unit_interpretation": i.unit_interpretation,
                                   "unit_price_inr": str(i.unit_price_inr), "line_total_inr": str(i.line_total_inr),
                                   "inventory_check": i.inventory_check, "source": i.source} for i in d.items],
                        "total_inr": str(sum((i.line_total_inr for i in d.items), order_svc.Decimal("0.00")))}
                       for d in drafts],
            "orders": [order_svc.order_record(s, o) for o in orders],
            "data_note": "Synthetic prototype data; not Marico data.",
        }

    def list_calls(self, s: Session, *, retailer_id: str | None = None, state: str | None = None,
                   limit: int = 100) -> list[dict]:
        stmt = select(CallSession).order_by(CallSession.started_at.desc())
        if retailer_id:
            stmt = stmt.where(CallSession.retailer_id == retailer_id)
        if state:
            stmt = stmt.where(CallSession.state == state.upper())
        out = []
        for c in s.scalars(stmt.limit(max(1, min(limit, 500)))):
            n = s.scalar(select(func.count()).select_from(ConversationMessage).where(
                ConversationMessage.call_id == c.call_id, ConversationMessage.role.in_(("agent", "retailer"))))
            out.append({"call_id": c.call_id, "retailer_id": c.retailer_id, "state": CallState(c.state).value,
                        "outcome": c.outcome.value if c.outcome else None, "llm_provider": c.llm_provider,
                        "started_at": c.started_at.isoformat(),
                        "ended_at": c.ended_at.isoformat() if c.ended_at else None,
                        "business_started_at": c.business_started_at.isoformat() if c.business_started_at else None,
                        "turns": n, "orders": (c.session_data or {}).get("orders", []), "simulated": True})
        return out
