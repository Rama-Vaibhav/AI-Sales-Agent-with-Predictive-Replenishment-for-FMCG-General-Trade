"""Claude conversation engine: Messages API with our own tool loop (docs/02 §2.5).

* Static system prompt and tool list first, cached (shared by every call). Per-turn state (call state, allowed
  tools, draft, pending clarification) goes in as a mid-conversation system message, so the cached prefix stays
  byte-identical and earlier thinking blocks stay valid. The transcript is append-only and replayed verbatim.
* Strict tool schemas, tool_choice auto (this model rejects forced tool choice). Every turn must end with the
  `reply_to_retailer` tool; text-only answers are accepted as a fallback and still guarded.
* At most 6 model calls per turn. Each tool call goes through the gateway (state + schema + scope checks).
* Output guards: one regeneration with feedback, then a safe template.
* Refusals: server-side refusal fallback is enabled (`fallbacks: "default"`); `stop_reason == "refusal"` is
  handled before content is read. Timeouts/errors: 20 s per request, one SDK retry, then a safe template; the
  orchestrator fails the call after two consecutive failed turns and schedules a callback.
"""
from __future__ import annotations

import json
import logging
from html import escape

import anthropic

from app.config import Settings
from app.core.audit import audit
from app.domain.enums import Actor

from ..guards import GuardResult
from ..language import detect_language, rule_based_reply_language
from ..templates import render
from ..tools import TOOL_DEFS, Gateway
from .base import TurnInput, TurnResult, check_reply
from .common import REPLY_TOOL, SYSTEM_PROMPT, retailer_block, script_feedback, turn_state_note

log = logging.getLogger("app.conversation.claude")
MAX_ROUNDS = 6
MAX_TOKENS = 8000
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Structured-outputs compile limits per request (platform docs, "Structured outputs"): above them the API returns
# 400 "Schema is too complex for compilation".
STRICT_LIMITS = {"tools": 20, "optional": 24, "union": 16}
# Read-only lookups stay non-strict to keep headroom under the limits; the gateway validates every call anyway.
NON_STRICT_LOOKUPS = frozenset({"get_replenishment_predictions", "get_product_catalog", "get_inventory",
                                "calculate_order_price"})

class ProviderFailure(Exception):
    pass


class ClaudeProvider:
    name = "anthropic"

    def __init__(self, settings: Settings, client: anthropic.Anthropic | None = None):
        if client is None:
            if settings.anthropic_api_key is None:
                raise ValueError("ANTHROPIC_API_KEY is not set")
            client = anthropic.Anthropic(api_key=settings.anthropic_api_key.get_secret_value(),
                                         timeout=settings.llm_timeout_seconds, max_retries=1)
        self.client = client
        self.model = settings.llm_model
        self.effort = settings.llm_effort
        self.tools = build_tool_list(strict=True)
        self.strict_enabled = True

    # ------------------------------------------------------------------ API
    def _create(self, messages: list[dict]):
        return self.client.beta.messages.create(
            model=self.model,
            max_tokens=MAX_TOKENS,
            system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
            tools=self.tools,
            tool_choice={"type": "auto"},
            messages=messages,
            output_config={"effort": self.effort},
            cache_control={"type": "ephemeral"},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )

    # ------------------------------------------------------------------ turn
    def run_turn(self, inp: TurnInput) -> TurnResult:
        gw = inp.gateway
        transcript = list(gw.sd.get("llm_transcript") or [])
        transcript.append({"role": "user", "content": self._user_content(gw, inp)})
        transcript.append({"role": "system", "content": self._turn_state(gw, inp)})
        lang = rule_based_reply_language(inp.retailer_language)
        usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
                 "cache_creation_input_tokens": 0, "fallback": False}
        regen_used = False
        reset_used = False
        script_retry_used = False
        rounds = 0
        while rounds < MAX_ROUNDS:
            rounds += 1
            try:
                resp = self._create(transcript)
            except anthropic.BadRequestError as e:
                if self.strict_enabled and _is_schema_error(e):
                    # the strict schemas did not compile: keep the call going without strict mode (the gateway
                    # still validates every argument) and say so in the log
                    log.error("Strict tool schemas rejected (%s); continuing without strict mode", e.message)
                    self.strict_enabled = False
                    self.tools = build_tool_list(strict=False)
                    continue
                if reset_used:
                    return self._fail(gw, transcript, lang, f"bad_request: {e.message}", usage, rounds)
                # the stored history was rejected: rebuild it from the plain transcript once and retry
                reset_used = True
                log.warning("Claude rejected the stored transcript (%s); retrying with a plain history", e.message)
                transcript = self._plain_history(gw, inp)
                transcript.append({"role": "user", "content": self._user_content(gw, inp)})
                transcript.append({"role": "system", "content": self._turn_state(gw, inp)})
                continue
            except (anthropic.APITimeoutError, anthropic.APIConnectionError) as e:
                return self._fail(gw, transcript, lang, f"{type(e).__name__}", usage, rounds)
            except anthropic.APIStatusError as e:
                return self._fail(gw, transcript, lang, f"api_error_{e.status_code}", usage, rounds)
            self._add_usage(usage, resp)
            if resp.stop_reason == "refusal":
                cat = getattr(getattr(resp, "stop_details", None), "category", None)
                return self._fail(gw, transcript, lang, f"refusal:{cat}", usage, rounds)
            if resp.stop_reason not in ("tool_use", "end_turn"):
                return self._fail(gw, transcript, lang, f"stop_reason:{resp.stop_reason}", usage, rounds)
            transcript.append({"role": "assistant",
                               "content": [b.to_dict(mode="json", exclude_none=True) for b in resp.content]})
            tool_uses = [b for b in resp.content if b.type == "tool_use"]
            if not tool_uses:  # plain text answer: accept it, still guarded
                text = "".join(b.text for b in resp.content if b.type == "text").strip()
                if not text:
                    return self._fail(gw, transcript, lang, "empty reply", usage, rounds)
                g = check_reply(gw, text)
                if g.ok:
                    return self._done(gw, transcript, None, TurnResult(
                        say=text, language=detect_language(text), english_gloss=text, rounds=rounds, usage=usage))
                self._audit_guard(gw, g, "text")
                if regen_used:
                    return self._templated(gw, transcript, None, g, lang, usage, rounds)
                regen_used = True
                transcript.append({"role": "user", "content": [{"type": "text", "text": (
                    f"<server_note>Your reply was not sent. {g.feedback()} Call reply_to_retailer with a corrected "
                    f"reply.</server_note>")}]})
                continue

            reply = next((b for b in tool_uses if b.name == "reply_to_retailer"), None)
            others = [b for b in tool_uses if b.name != "reply_to_retailer"]
            results = []
            for b in others:
                res = gw.execute(b.name, dict(b.input or {}))
                results.append({"type": "tool_result", "tool_use_id": b.id,
                                "content": json.dumps(res, ensure_ascii=False, default=str),
                                "is_error": not res.get("ok", True)})
            if reply is not None:
                if others:
                    results.append(_tool_result(reply.id, "Not sent: you called other tools in the same step. Read "
                                                          "their results, then call reply_to_retailer again.", True))
                    transcript.append({"role": "user", "content": results})
                    continue
                args = dict(reply.input or {})
                say = str(args.get("say") or "").strip()
                g = check_reply(gw, say) if say else GuardResult([{"guard": "EMPTY", "message": "Empty reply."}])
                wrong_script = script_feedback(inp, say) if g.ok and not script_retry_used else None
                if wrong_script:  # one rewrite in the right script; after that the reply is sent as it is
                    script_retry_used = True
                    results.append(_tool_result(reply.id, wrong_script, True))
                    transcript.append({"role": "user", "content": results})
                    continue
                if g.ok:
                    return self._done(gw, transcript, reply.id, TurnResult(
                        say=say, language=args.get("language") or detect_language(say),
                        english_gloss=args.get("english_gloss") or say,
                        retailer_intent=args.get("retailer_intent"),
                        retailer_english_gloss=args.get("retailer_english_gloss"),
                        guard_trips=[], rounds=rounds, usage=usage))
                self._audit_guard(gw, g, "reply_to_retailer")
                if regen_used:
                    return self._templated(gw, transcript, reply.id, g, lang, usage, rounds)
                regen_used = True
                results.append(_tool_result(reply.id, f"Not sent. {g.feedback()} Call reply_to_retailer again "
                                                      f"with a corrected reply.", True))
            transcript.append({"role": "user", "content": results})
        return self._fail(gw, transcript, lang, "tool round limit reached", usage, rounds)

    # ------------------------------------------------------------------ building messages
    def _user_content(self, gw: Gateway, inp: TurnInput) -> list[dict]:
        content: list[dict] = []
        pending = gw.sd.get("llm_pending_reply")
        if pending:
            content.append(_tool_result(pending["id"], pending["content"], False))
        content.append({"type": "text", "text": retailer_block(inp)})
        return content

    def _turn_state(self, gw: Gateway, inp: TurnInput) -> str:
        return turn_state_note(gw, inp)

    def _plain_history(self, gw: Gateway, inp: TurnInput) -> list[dict]:
        """A plain-text history from the stored messages (used once if the API rejects the stored transcript)."""
        from app.db.models import ConversationMessage
        from sqlalchemy import select
        rows = gw.s.scalars(select(ConversationMessage).where(
            ConversationMessage.call_id == gw.call.call_id, ConversationMessage.role.in_(("agent", "retailer")))
            .order_by(ConversationMessage.seq)).all()
        if inp.retailer_text and rows and rows[-1].role == "retailer":
            rows = rows[:-1]  # the current message is sent separately
        msgs: list[dict] = [{"role": "user", "content": "<call_event>Call connected (history resumed).</call_event>"}]
        for m in rows:
            role = "assistant" if m.role == "agent" else "user"
            text = m.text if role == "assistant" else f"<retailer_said>{escape(m.text or '', quote=False)}</retailer_said>"
            if msgs[-1]["role"] == role:
                msgs[-1]["content"] += "\n" + text
            else:
                msgs.append({"role": role, "content": text})
        if msgs[-1]["role"] == "user":
            msgs.append({"role": "assistant", "content": "(listening)"})
        gw.put(llm_pending_reply=None)
        return msgs

    # ------------------------------------------------------------------ outcomes
    def _save(self, gw: Gateway, transcript: list[dict], pending_reply: dict | None) -> None:
        gw.put(llm_transcript=transcript, llm_pending_reply=pending_reply)

    def _done(self, gw: Gateway, transcript: list[dict], reply_id: str | None, result: TurnResult) -> TurnResult:
        self._save(gw, transcript, {"id": reply_id, "content": "delivered"} if reply_id else None)
        return result

    def _templated(self, gw: Gateway, transcript: list[dict], reply_id: str | None, g: GuardResult, lang: str,
                   usage: dict, rounds: int) -> TurnResult:
        say, gloss, used_lang = safe_template(gw, g, lang)
        if reply_id:
            self._save(gw, transcript, {"id": reply_id, "content": f"Your reply was replaced by the server's safe "
                                                                   f"wording: {say}"})
        else:
            transcript.append({"role": "user", "content": [{"type": "text", "text": (
                f"<server_note>Your reply was replaced by the server's safe wording: {say}</server_note>")}]})
            transcript.append({"role": "assistant", "content": [{"type": "text", "text": say}]})
            self._save(gw, transcript, None)
        return TurnResult(say=say, language=used_lang, english_gloss=gloss, used_template=True,
                          guard_trips=g.trips, rounds=rounds, usage=usage)

    def _fail(self, gw: Gateway, transcript: list[dict], lang: str, reason: str, usage: dict,
              rounds: int) -> TurnResult:
        log.warning("Claude turn failed: %s", reason)
        say, gloss = render("technical_retry", lang)
        if transcript and transcript[-1]["role"] == "assistant":
            # the last model message may hold tool calls with no results: close them before the template reply
            pending = [b for b in transcript[-1]["content"] if isinstance(b, dict) and b.get("type") == "tool_use"]
            if pending:
                transcript.append({"role": "user", "content": [
                    _tool_result(b["id"], "Not executed: the turn was interrupted.", True) for b in pending]})
        transcript.append({"role": "assistant", "content": [{"type": "text", "text": say}]})
        self._save(gw, transcript, None)
        return TurnResult(say=say, language=lang, english_gloss=gloss, used_template=True, failed=True,
                          failure_reason=reason, rounds=rounds, usage=usage)

    @staticmethod
    def _add_usage(usage: dict, resp) -> None:
        u = getattr(resp, "usage", None)
        if u is None:
            return
        for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
            usage[k] += int(getattr(u, k, 0) or 0)
        iters = getattr(u, "iterations", None) or []
        if any(getattr(it, "type", None) == "fallback_message" for it in iters):
            usage["fallback"] = True
            usage["served_by"] = getattr(resp, "model", None)

    @staticmethod
    def _audit_guard(gw: Gateway, g: GuardResult, where: str) -> None:
        audit(gw.s, actor=Actor.SYSTEM, action="GUARD_TRIPPED", entity_type="call", entity_id=gw.call.call_id,
              call_id=gw.call.call_id, payload={"where": where, "trips": g.trips, "engine": "anthropic"})
        gw.s.commit()


def _schema_shape(schema: dict) -> tuple[int, int]:
    """(optional, union-typed) parameter counts of one schema, nested objects included."""
    optional = union = 0
    required = set(schema.get("required", []))
    for name, p in schema.get("properties", {}).items():
        optional += name not in required
        union += "anyOf" in p or isinstance(p.get("type"), list)
        for sub in (p, p.get("items") if isinstance(p.get("items"), dict) else None):
            if sub is not None and sub.get("type") == "object" and sub is not schema:
                o, u = _schema_shape(sub)
                optional, union = optional + o, union + u
    return optional, union


def build_tool_list(*, strict: bool) -> list[dict]:
    """The tools sent to Claude. With strict, tools that take arguments and change or decide something get
    `strict: true`; the totals are checked against the compile limits so a schema change fails here, not live."""
    tools = []
    for t in TOOL_DEFS + [REPLY_TOOL]:
        t = dict(t)
        t.pop("strict", None)
        if strict and t["input_schema"].get("properties") and t["name"] not in NON_STRICT_LOOKUPS:
            t["strict"] = True
        tools.append(t)
    strict_tools = [t for t in tools if t.get("strict")]
    optional = sum(_schema_shape(t["input_schema"])[0] for t in strict_tools)
    union = sum(_schema_shape(t["input_schema"])[1] for t in strict_tools)
    if (len(strict_tools) > STRICT_LIMITS["tools"] or optional > STRICT_LIMITS["optional"]
            or union > STRICT_LIMITS["union"]):
        raise ValueError(f"Strict tool schemas exceed the API limits: {len(strict_tools)} tools, {optional} "
                         f"optional and {union} union-typed parameters (limits {STRICT_LIMITS})")
    return tools


def _is_schema_error(e: anthropic.BadRequestError) -> bool:
    text = str(getattr(e, "message", "") or e).lower()
    return "schema" in text and ("complex" in text or "compil" in text or "strict" in text)


def _tool_result(tool_use_id: str, content: str, is_error: bool) -> dict:
    out = {"type": "tool_result", "tool_use_id": tool_use_id, "content": content}
    if is_error:
        out["is_error"] = True
    return out


def safe_template(gw: Gateway, g: GuardResult, lang: str) -> tuple[str, str, str]:
    """The fixed wording used when a reply fails its guards twice."""
    kinds = {t["guard"] for t in g.trips}
    lang = lang if lang in ("en", "hi-Latn") else "en"
    if "FIDELITY" in kinds and gw.turn.summary and gw.turn.summary.get("canonical_text"):
        text = gw.turn.summary["canonical_text"]
        return text, text, "en"
    if kinds & {"DISCOUNT", "PRICE"}:
        say, gloss = render("discount", lang)
    elif "DISCLOSURE" in kinds:
        say, gloss = render("verify_again", lang, store=gw.retailer.name)
    elif "CROSS_SELL_REPEAT" in kinds:
        say, gloss = render("anything_else", lang)
    elif "SHELF_STOCK" in kinds:
        say, gloss = render("discovery_open", lang)
    else:
        say, gloss = render("technical_retry", lang)
    return say, gloss, lang
