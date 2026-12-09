"""Gemini conversation engine: `generate_content` with our own tool loop (docs/02 §2.5).

* Same rules, reply tool and per-turn state as the Claude engine (providers/common.py); same gateway, guards and
  confirmation gates. The model never touches the database and never names a retailer.
* Function calling in ANY mode, restricted on every request to the tools the state machine allows in the current
  state (plus `reply_to_retailer`). So the model must act through a tool each step, and cannot even emit a call the
  state forbids; the gateway still checks every call.
* The transcript is stored as Gemini `Content` objects (JSON), replayed unchanged so thought signatures survive.
* At most 6 model requests per turn. Output guards: one regeneration with feedback, then a safe template.
  Blocked or failed responses, timeouts and API errors give a safe "please repeat" template; the orchestrator fails
  the call after two consecutive failed turns and schedules a callback. On 429/500/503/504: a retry on the fallback
  model, then one more on the main model after a short pause.
"""
from __future__ import annotations

import json
import logging
import time
from html import escape

import httpx2
from google import genai
from google.genai import errors, types

from app.config import Settings
from app.domain.enums import CallState

from ..guards import GuardResult
from ..language import detect_language, rule_based_reply_language
from ..state_machine import allowed_tools
from ..templates import render
from ..tools import TOOL_DEFS, Gateway
from .base import TurnInput, TurnResult, check_reply
from .claude import safe_template
from .common import REPLY_TOOL, SYSTEM_PROMPT, retailer_block, script_feedback, turn_state_note

log = logging.getLogger("app.conversation.gemini")
MAX_ROUNDS = 6
MAX_OUTPUT_TOKENS = 4000
REPLY = "reply_to_retailer"
_RETRY_CODES = {429, 500, 503, 504}
# finish reasons that mean "no usable answer"
_BLOCKED = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "LANGUAGE", "MODEL_ARMOR",
            "OTHER", "MALFORMED_RESPONSE", "MISSING_THOUGHT_SIGNATURE", "MAX_TOKENS"}


def build_declarations() -> list[types.FunctionDeclaration]:
    return [types.FunctionDeclaration(name=t["name"], description=t["description"],
                                      parameters_json_schema=t["input_schema"]) for t in TOOL_DEFS + [REPLY_TOOL]]


class GeminiProvider:
    name = "gemini"

    def __init__(self, settings: Settings, client: genai.Client | None = None):
        if client is None:
            if settings.gemini_api_key is None:
                raise ValueError("GEMINI_API_KEY is not set")
            client = genai.Client(api_key=settings.gemini_api_key.get_secret_value(),
                                  http_options=types.HttpOptions(timeout=int(settings.gemini_timeout_seconds * 1000)))
        self.client = client
        self.model = settings.gemini_model
        self.fallback_model = settings.gemini_fallback_model or settings.gemini_model
        self.thinking = settings.gemini_thinking_level.upper()
        self.tools = [types.Tool(function_declarations=build_declarations())]

    # ------------------------------------------------------------------ API
    def config(self, state: CallState) -> types.GenerateContentConfig:
        return types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=self.tools,
            tool_config=types.ToolConfig(function_calling_config=types.FunctionCallingConfig(
                mode="ANY", allowed_function_names=allowed_tools(state) + [REPLY])),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            thinking_config=types.ThinkingConfig(thinking_level=self.thinking),
            max_output_tokens=MAX_OUTPUT_TOKENS,
        )

    def _generate(self, contents: list[dict], state: CallState):
        """One request, with up to two retries when Google is overloaded (429/5xx): first on the fallback model, then
        on the main model again after a short pause. A timeout gets one retry on the fallback model only, so a slow
        turn does not get slower."""
        payload = [types.Content.model_validate(c) for c in contents]
        attempts = [(self.model, 0.0), (self.fallback_model, 0.2), (self.model, 1.5)]
        for n, (model, pause) in enumerate(attempts):
            if pause:
                time.sleep(pause)
            last = n == len(attempts) - 1
            try:
                resp = self.client.models.generate_content(model=model, contents=payload, config=self.config(state))
                return resp, model
            except errors.APIError as e:
                if not last and e.code in _RETRY_CODES:
                    log.warning("Gemini %s returned %s; retrying on %s", model, e.code, attempts[n + 1][0])
                    continue
                raise
            except Exception as e:  # network timeout or connection error from the HTTP client
                if n == 0 and _is_transient(e):
                    log.warning("Gemini %s request failed (%s); retrying once on %s", model, type(e).__name__,
                                self.fallback_model)
                    continue
                raise TransientError(type(e).__name__) from e
        raise TransientError("retry failed")

    # ------------------------------------------------------------------ turn
    def run_turn(self, inp: TurnInput) -> TurnResult:
        gw = inp.gateway
        transcript: list[dict] = list(gw.sd.get("llm_transcript") or [])
        transcript.append(self._user_turn(gw, inp))
        lang = rule_based_reply_language(inp.retailer_language)
        usage = {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "cache_read_input_tokens": 0,
                 "model": self.model}
        regen_used = reset_used = script_retry_used = False
        rounds = 0
        while rounds < MAX_ROUNDS:
            rounds += 1
            state = CallState(gw.call.state)
            try:
                resp, served_by = self._generate(transcript, state)
            except TransientError as e:
                return self._fail(gw, transcript, lang, f"transient:{e}", usage, rounds)
            except errors.APIError as e:
                if e.code == 400 and not reset_used:
                    # the stored history was rejected: rebuild it as plain text once and retry
                    reset_used = True
                    log.warning("Gemini rejected the stored transcript (%s); retrying with a plain history", e)
                    transcript = self._plain_history(gw, inp)
                    transcript.append(self._user_turn(gw, inp))
                    continue
                return self._fail(gw, transcript, lang, f"api_error_{e.code}", usage, rounds)
            self._add_usage(usage, resp)
            if served_by != self.model:
                usage["fallback_model"] = served_by
            block = getattr(resp.prompt_feedback, "block_reason", None) if resp.prompt_feedback else None
            if block:
                return self._fail(gw, transcript, lang, f"blocked:{block}", usage, rounds)
            if not resp.candidates or resp.candidates[0].content is None or not resp.candidates[0].content.parts:
                reason = resp.candidates[0].finish_reason if resp.candidates else None
                return self._fail(gw, transcript, lang, f"empty:{_reason(reason)}", usage, rounds)
            cand = resp.candidates[0]
            reason = _reason(cand.finish_reason)
            content = cand.content
            if not content.role:
                content.role = "model"
            calls = [p.function_call for p in content.parts if p.function_call]
            if reason in _BLOCKED and not calls:
                return self._fail(gw, transcript, lang, f"finish:{reason}", usage, rounds)
            transcript.append(content.model_dump(mode="json", exclude_none=True))

            if not calls:  # ANY mode should prevent this; accept guarded text as a fallback
                text = "".join(p.text or "" for p in content.parts if not p.thought).strip()
                if not text:
                    return self._fail(gw, transcript, lang, f"no tool call ({reason})", usage, rounds)
                g = check_reply(gw, text)
                if g.ok:
                    return self._done(gw, transcript, None, TurnResult(
                        say=text, language=detect_language(text), english_gloss=text, rounds=rounds, usage=usage))
                return self._templated(gw, transcript, None, g, lang, usage, rounds)

            reply = next((c for c in calls if c.name == REPLY), None)
            others = [c for c in calls if c.name != REPLY]
            parts: list[dict] = []
            for c in others:
                res = gw.execute(c.name, dict(c.args or {}))
                parts.append(_response_part(c, res))
            if reply is not None:
                if others:
                    parts.append(_response_part(reply, {"ok": False, "error": "NOT_SENT", "message": (
                        "Not sent: you called other tools in the same step. Read their results, then call "
                        "reply_to_retailer again.")}))
                    transcript.append({"role": "user", "parts": parts})
                    continue
                args = dict(reply.args or {})
                say = str(args.get("say") or "").strip()
                g = check_reply(gw, say) if say else GuardResult([{"guard": "EMPTY", "message": "Empty reply."}])
                wrong_script = script_feedback(inp, say) if g.ok and not script_retry_used else None
                if wrong_script:  # one rewrite in the right script; after that the reply is sent as it is
                    script_retry_used = True
                    log.info("Gemini reply in the wrong script; asking once for a rewrite")
                    parts.append(_response_part(reply, {"ok": False, "error": "WRONG_SCRIPT", "message": wrong_script}))
                    transcript.append({"role": "user", "parts": parts})
                    continue
                if g.ok:
                    return self._done(gw, transcript, reply, TurnResult(
                        say=say, language=args.get("language") or detect_language(say),
                        english_gloss=args.get("english_gloss") or say,
                        retailer_intent=args.get("retailer_intent"),
                        retailer_english_gloss=args.get("retailer_english_gloss"),
                        rounds=rounds, usage=usage))
                self._audit_guard(gw, g)
                if regen_used:
                    return self._templated(gw, transcript, reply, g, lang, usage, rounds)
                regen_used = True
                parts.append(_response_part(reply, {"ok": False, "error": "NOT_SENT", "message": (
                    f"Not sent. {g.feedback()} Call reply_to_retailer again with a corrected reply.")}))
            transcript.append({"role": "user", "parts": parts})
        return self._fail(gw, transcript, lang, "tool round limit reached", usage, rounds)

    # ------------------------------------------------------------------ messages
    def _user_turn(self, gw: Gateway, inp: TurnInput) -> dict:
        parts: list[dict] = []
        pending = gw.sd.get("llm_pending_reply")
        if pending:  # close the previous turn's reply call
            parts.append({"function_response": {"id": pending.get("id"), "name": REPLY,
                                                "response": {"result": pending["content"]}}})
        parts.append({"text": retailer_block(inp)})
        parts.append({"text": turn_state_note(gw, inp)})
        return {"role": "user", "parts": parts}

    def _plain_history(self, gw: Gateway, inp: TurnInput) -> list[dict]:
        from sqlalchemy import select

        from app.db.models import ConversationMessage
        rows = gw.s.scalars(select(ConversationMessage).where(
            ConversationMessage.call_id == gw.call.call_id, ConversationMessage.role.in_(("agent", "retailer")))
            .order_by(ConversationMessage.seq)).all()
        if inp.retailer_text and rows and rows[-1].role == "retailer":
            rows = rows[:-1]
        msgs: list[dict] = [{"role": "user", "parts": [{"text": "<call_event>Call connected (history resumed)."
                                                                 "</call_event>"}]}]
        for m in rows:
            role = "model" if m.role == "agent" else "user"
            text = m.text if role == "model" else f"<retailer_said>{escape(m.text or '', quote=False)}</retailer_said>"
            if msgs[-1]["role"] == role:
                msgs[-1]["parts"].append({"text": text})
            else:
                msgs.append({"role": role, "parts": [{"text": text}]})
        if msgs[-1]["role"] == "user":
            msgs.append({"role": "model", "parts": [{"text": "(listening)"}]})
        gw.put(llm_pending_reply=None)
        return msgs

    # ------------------------------------------------------------------ outcomes
    def _save(self, gw: Gateway, transcript: list[dict], pending: dict | None) -> None:
        gw.put(llm_transcript=transcript, llm_pending_reply=pending)

    def _done(self, gw: Gateway, transcript: list[dict], reply: types.FunctionCall | None,
              result: TurnResult) -> TurnResult:
        self._save(gw, transcript, {"id": reply.id, "content": "delivered"} if reply is not None else None)
        return result

    def _templated(self, gw: Gateway, transcript: list[dict], reply: types.FunctionCall | None, g: GuardResult,
                   lang: str, usage: dict, rounds: int) -> TurnResult:
        say, gloss, used_lang = safe_template(gw, g, lang)
        if reply is not None:
            self._save(gw, transcript, {"id": reply.id, "content": f"Your reply was replaced by the server's safe "
                                                                   f"wording: {say}"})
        else:
            transcript.append({"role": "user", "parts": [{"text": (
                f"<server_note>Your reply was replaced by the server's safe wording: {say}</server_note>")}]})
            transcript.append({"role": "model", "parts": [{"text": say}]})
            self._save(gw, transcript, None)
        return TurnResult(say=say, language=used_lang, english_gloss=gloss, used_template=True,
                          guard_trips=g.trips, rounds=rounds, usage=usage)

    def _fail(self, gw: Gateway, transcript: list[dict], lang: str, reason: str, usage: dict,
              rounds: int) -> TurnResult:
        log.warning("Gemini turn failed: %s", reason)
        say, gloss = render("technical_retry", lang)
        if transcript and transcript[-1]["role"] == "model":
            # close calls that were never answered before the template reply
            pending = [p["function_call"] for p in transcript[-1].get("parts", []) if p.get("function_call")]
            if pending:
                transcript.append({"role": "user", "parts": [
                    {"function_response": {"id": c.get("id"), "name": c.get("name"),
                                           "response": {"ok": False, "error": "Not executed: the turn was "
                                                                              "interrupted."}}} for c in pending]})
        if transcript and transcript[-1]["role"] == "user":
            transcript.append({"role": "model", "parts": [{"text": say}]})
        self._save(gw, transcript, None)
        return TurnResult(say=say, language=lang, english_gloss=gloss, used_template=True, failed=True,
                          failure_reason=reason, rounds=rounds, usage=usage)

    @staticmethod
    def _add_usage(usage: dict, resp) -> None:
        u = getattr(resp, "usage_metadata", None)
        if u is None:
            return
        usage["input_tokens"] += int(u.prompt_token_count or 0)
        usage["output_tokens"] += int(u.candidates_token_count or 0)
        usage["thinking_tokens"] += int(u.thoughts_token_count or 0)
        usage["cache_read_input_tokens"] += int(u.cached_content_token_count or 0)

    @staticmethod
    def _audit_guard(gw: Gateway, g: GuardResult) -> None:
        from app.core.audit import audit
        from app.domain.enums import Actor
        audit(gw.s, actor=Actor.SYSTEM, action="GUARD_TRIPPED", entity_type="call", entity_id=gw.call.call_id,
              call_id=gw.call.call_id, payload={"where": REPLY, "trips": g.trips, "engine": "gemini"})
        gw.s.commit()


class TransientError(Exception):
    pass


def _is_transient(e: Exception) -> bool:
    name = type(e).__name__.lower()
    return isinstance(e, (TimeoutError, ConnectionError, httpx2.HTTPError)) or "timeout" in name or "connect" in name


def _reason(r) -> str:
    if r is None:
        return "NONE"
    return getattr(r, "value", None) or getattr(r, "name", None) or str(r)


def _response_part(call: types.FunctionCall, result: dict) -> dict:
    return {"function_response": {"id": call.id, "name": call.name,
                                  "response": json.loads(json.dumps(result, ensure_ascii=False, default=str))}}
