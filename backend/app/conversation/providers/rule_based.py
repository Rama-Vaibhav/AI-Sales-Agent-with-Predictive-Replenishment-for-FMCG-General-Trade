"""Rule-based conversation engine: the offline fallback when no LLM key is configured (shown in the UI as
RULE-BASED MODE, never silently).

Deterministic keyword/regex understanding of English and romanised Hindi (Hinglish), with Devanagari Hindi read
through the shared lexicons. Replies come from fixed templates. Every action goes through the same tool gateway as
the Claude engine, so the same state machine, stock, price, confirmation and DNC rules apply. Limits: no free
conversation, no languages other than English/Hindi (the agent offers a colleague who speaks the language).
"""
from __future__ import annotations

import re
from datetime import date

from app.domain.enums import CallState
from app.services.catalog import normalise as catalog_normalise
from app.services.catalog import resolve_product
from app.services.confirmation import NEGATE, STRONG, WEAK, _any, classify_confirmation, normalise_text
from app.services.exceptions import parse_callback_time
from app.services.orders import money
from app.services.quantity import CASE_WORDS, DOUBLE_LAST, DOZEN, NUMBER_WORDS, RANGE, SAME_AS_LAST, VAGUE

from ..language import name_of, rule_based_reply_language
from ..templates import render
from ..tools import MIN_STT_CONFIDENCE, identity_lexicon
from .base import TurnInput, TurnResult

S = CallState


def _rx(*alts: str) -> re.Pattern:
    return re.compile(r"\b(" + "|".join(alts) + r")\b")


DNC = _rx(r"don'?t call", r"do not call", r"never call", r"stop calling", r"call mat (karna|karo|kijiye|kariye)",
          r"phone mat (karna|karo|kijiye|kariye)", r"dobara (call|phone) mat", r"remove my number", r"no more calls",
          r"mat karna call", r"call band karo", r"phir se call mat", r"kabhi call mat")
HUMAN = _rx(r"human", r"real person", r"manager", r"insaan se", r"kisi (aadmi|insaan|bande) se", r"salesman",
            r"sales (person|rep|wale)", r"asli (aadmi|insaan)", r"representative", r"talk to (a )?person",
            r"speak to (a )?person", r"person se baat", r"aadmi se baat", r"not a (robot|machine|bot)",
            r"robot se nahi", r"real human")
COMPLAINT = _rx(r"complaint", r"shikayat", r"wrong quantity", r"galat quantity", r"kam (aaya|aayi|aaye|mila|mili|tha)",
                r"short (aaya|supply|delivery|tha)", r"less than (i |we )?ordered", r"damaged", r"toota", r"tuta",
                r"tooti", r"phata", r"leak(ing)?", r"expired", r"wrong product", r"galat (product|maal|saman|item)",
                r"late delivery", r"delivery (late|nahi aayi|nahi aaya)", r"not delivered", r"overcharged",
                r"missing")
COMPLAINT_GENERIC = _rx(r"complaint", r"shikayat")
CALLBACK = _rx(r"busy", r"call (me )?(back )?later", r"baad mein", r"baad me", r"later", r"abhi (time )?nahi hai",
               r"time nahi hai", r"free nahi", r"call (me )?(back )?(after|at|tomorrow|kal|in)",
               r"kal (call|phone|baat)", r"phir (se )?(call|phone)", r"thodi der (baad|mein)", r"call back",
               r"callback", r"\d+ baje", r"after \d+", r"(ghante|minute|minutes|hours?) (baad|later|mein)")
STRONG_DECLINE = _rx(r"not interested", r"interest nahi", r"interested nahi", r"kuch nahi chahiye", r"kuch nahi lena",
                     r"koi zarurat nahi", r"no need of anything", r"don'?t want anything", r"mujhe kuch nahi",
                     r"nahi lena kuch", r"order nahi karna", r"no order today", r"aaj kuch nahi")
DISCOUNT = _rx(r"discount", r"scheme", r"chhoot", r"chhut", r"\d+ ?%", r"\d+ percent", r"percent", r"margin",
               r"cashback", r"sasta", r"(rate|price|daam|dam) kam", r"offer (do|dijiye|de do|chahiye|milega|hai kya)",
               r"\d+ off", r"free (goods|piece|pieces)")
STOCK_ENOUGH = _rx(r"stock (hai|enough|sufficient|full|pada hai|bhara|bhari|abhi hai)", r"enough stock",
                   r"have enough", r"abhi (stock )?(hai|pada hai)", r"maal (pada|bhara|hai)", r"already (have|stocked)",
                   r"stocked up", r"bahut (stock|maal)", r"still have", r"sufficient", r"enough hai",
                   r"zarurat nahi abhi", r"abhi zarurat nahi", r"stock theek hai", r"stock is (ok|fine|good|enough)")
COMPETITOR = _rx(r"competitor", r"dusri company", r"doosri company", r"other company", r"other brand", r"dabur",
                 r"patanjali", r"emami", r"bajaj", r"fortune", r"dhara", r"godrej", r"keo karpin",
                 r"(scheme|offer|discount) (de rahi|de raha|de rahe|chal raha|chal rahi|mil raha|mil rahi|diya|di)")
DONE = _rx(r"that'?s all", r"thats it", r"that is all", r"nothing else", r"bas", r"itna hi", r"aur kuch nahi",
           r"kuch aur nahi", r"no more", r"nothing more", r"that'?ll be all", r"bas itna", r"aur nahi")
PRICE_Q = _rx(r"price", r"rate", r"kitne ka", r"kitne ki", r"kitna (hai|padega)", r"how much", r"cost", r"daam", r"mrp")
DELIVERY_Q = _rx(r"delivery", r"kab (aayega|aayegi|milega|milegi|pahunchega|aaega)", r"when will (it|they) (come|arrive)")
STOCK_LOW = _rx(r"khatam", r"low", r"kam hai", r"finish(ed)?", r"stock nahi", r"nahi hai stock", r"out of stock",
                r"chahiye", r"bhej do", r"bhejo", r"bhej dijiye", r"send", r"refill", r"need", r"order kar", r"daal do",
                r"add kar", r"add it", r"running out")
REMOVE = _rx(r"remove", r"hata", r"hatao", r"hata do", r"nikal do", r"nikalo", r"delete", r"mat bhejo")
LEAVE = _rx(r"rehne do", r"leave it", r"cancel", r"chhodo", r"chhod do", r"forget it", r"abhi nahi")
ORDINAL = [(_rx(r"first", r"pehla", r"pehli", r"pahla", r"1st"), 0), (_rx(r"second", r"doosra", r"dusra",
                                                                          r"doosri", r"dusri", r"2nd"), 1),
           (_rx(r"third", r"teesra", r"teesri", r"3rd"), 2)]
_UNIT_AFTER = r"(piece|pieces|pcs|pc|packet|packets|bottle|bottles|dozen|darjan|box|boxes|peti|dabba|sachet|sachets|" \
              r"unit|units|kilo|kg|litre|ltr|pack|packs|jar|jars)"
_AMBIG_NUM = {"do", "no", "sat", "tin", "che", "bara", "tera", "sola", "bis", "tis", "ath", "chah"}
def _join(parts) -> str:
    return re.sub(r"\s{2,}", " ", " ".join(x.strip() for x in parts if x and x.strip()))


# Asking us for a price concession, as opposed to reporting what a competitor offers.
DISCOUNT_ASK = _rx(r"(aap|aapki company|marico|tum|you) (bhi|bhee|also|too)", r"(hume|humein|hamein|mujhe) bhi",
                   r"milega", r"mil sakta", r"mil sakti", r"de sakte", r"de sakti", r"de do", r"dijiye", r"can you",
                   r"could you", r"give (me|us)", r"\bmatch\b", r"chahiye", r"\?", r"kitna (discount|off)",
                   r"(discount|scheme|offer) (hai kya|kya hai)", r"kuch (kam|discount)")
_DISCOUNT_NUMBERS = re.compile(r"\d+(\.\d+)?\s*(%|percent|per cent|off)", re.I)
_PACK_ANY = re.compile(r"(\d+(?:\.\d+)?)\s*(ml|litre|g|kg)\b")
# The wrong value in a correction: English "not 4" ("6 not 4"), Hindi word order "4 nahi" ("4 nahi, 6").
_NOT_N = re.compile(r"\bnot\s+\d+\b|\b\d+\s+(nahi|nahin)\b")
COMPLAINT_CATEGORY = [
    ("WRONG_QUANTITY", _rx(r"quantity", r"kam (aaya|aayi|aaye|mila|mili|tha)", r"short", r"less than")),
    ("DAMAGED", _rx(r"damaged", r"toota", r"tuta", r"tooti", r"phata", r"leak(ing)?", r"expired")),
    ("WRONG_PRODUCT", _rx(r"wrong product", r"galat (product|maal|saman|item)")),
    ("DELIVERY", _rx(r"delivery", r"not delivered", r"missing")),
    ("PRICING", _rx(r"overcharged", r"price", r"rate", r"bill")),
]


def _affirm(t: str) -> bool:
    return _any(STRONG, t) or _any(WEAK, t)


def _negate(t: str) -> bool:
    return _any(NEGATE, t)


def _date_text(iso: str | None) -> str:
    if not iso:
        return "earlier"
    d = date.fromisoformat(iso)
    return f"{d.day} {d:%b}"


def _options(names: list[str], lang: str) -> str:
    if len(names) == 1:
        return names[0]
    joiner = " ya " if lang == "hi-Latn" else " or "
    return ", ".join(names[:-1]) + joiner + names[-1]


class RuleBasedProvider:
    name = "rule_based"

    def run_turn(self, inp: TurnInput) -> TurnResult:
        return _Turn(inp).run()


class _Turn:
    def __init__(self, inp: TurnInput):
        self.inp = inp
        self.gw = inp.gateway
        self.raw = (inp.retailer_text or "").strip()
        self.t = normalise_text(self.raw)
        self.lang = rule_based_reply_language(inp.retailer_language)
        self.parts: list[tuple[str, str]] = []
        self.intent: str | None = None

    # ------------------------------------------------------------------ plumbing
    @property
    def state(self) -> CallState:
        return self.gw.state

    @property
    def sd(self) -> dict:
        return self.gw.sd

    @property
    def ctx(self) -> dict:
        return self.gw.call.context_snapshot or {}

    def say(self, key: str, **kw) -> None:
        self.parts.append(render(key, self.lang, **kw))

    def say_raw(self, text: str, gloss: str | None = None) -> None:
        self.parts.append((text, gloss or text))

    def tool(self, name: str, **args) -> dict:
        return self.gw.execute(name, args)

    @property
    def pending(self) -> dict | None:
        return self.sd.get("rb_pending")

    def set_pending(self, p: dict | None) -> None:
        self.gw.put(rb_pending=p)

    def complete(self, outcome: str) -> None:
        self.set_pending(None)
        self.tool("complete_call", outcome=outcome)

    def result(self) -> TurnResult:
        if self.intent and self.intent != "UNCLEAR":
            self.gw.put(consecutive_unclear=0)
        return TurnResult(say=_join(p[0] for p in self.parts),
                          language=self.lang, english_gloss=_join(p[1] for p in self.parts),
                          retailer_intent=self.intent,
                          retailer_english_gloss=self.raw if self.inp.retailer_language == "en" else None,
                          used_template=True)

    # ------------------------------------------------------------------ entry
    def run(self) -> TurnResult:
        if self.inp.event == "CALL_ANSWERED":
            return self.opening()
        if self.inp.retailer_language not in ("en", "hi-Latn", "hi"):
            self.unsupported_language()
            return self.result()
        if self.inp.stt_confidence is not None and self.inp.stt_confidence < MIN_STT_CONFIDENCE:
            self.unclear(low_stt=True)
            return self.result()
        st = self.state
        if st == S.RETAILER_VERIFICATION:
            self.pre_verification()
        elif st in (S.DECLINED, S.CALLBACK_REQUESTED, S.ESCALATION_REQUESTED, S.DNC_REQUESTED):
            self.closing_state()
        else:
            self.verified_turn()
        if not self.parts:
            self.unclear()
        return self.result()

    def opening(self) -> TurnResult:
        call_lang = self.gw.call.language_initial
        self.lang = "hi-Latn" if call_lang in ("hi", "hi-Latn") else "en"
        self.say("opening", store=self.gw.retailer.name)
        if self.lang == "en" and call_lang != "en":
            self.say("opening_language_note")
        self.intent = "CALL_START"
        return self.result()

    def unsupported_language(self) -> None:
        name = name_of(self.inp.retailer_language)
        self.lang = "en"
        p = self.pending or {}
        if p.get("type") == "LANG_CALLBACK":
            if _affirm(self.t):
                self.intent = "LANGUAGE_SWITCH"
                self.tool("create_escalation", reason="LANGUAGE_UNSUPPORTED",
                          details=f"Retailer speaks {name}; rule-based agent supports English/Hindi only")
                self.say("human")
                self.complete("ESCALATED")
                return
            if _negate(self.t) or p.get("asked", 0) >= 2:
                self.intent = "LANGUAGE_SWITCH"
                self.say("goodbye")
                self.complete("UNVERIFIED" if self.gw.call.verified_at is None else "NO_ORDER")
                return
        self.intent = "LANGUAGE_SWITCH"
        self.say("language_unsupported", language=name)
        self.set_pending({"type": "LANG_CALLBACK", "asked": p.get("asked", 0) + 1})

    # ------------------------------------------------------------------ before verification
    def pre_verification(self) -> None:
        p = self.pending or {}
        if DNC.search(self.t):
            return self.dnc()
        if HUMAN.search(self.t):
            return self.human()
        if CALLBACK.search(self.t) or p.get("type") == "CALLBACK_TIME":
            return self.callback_flow()
        lex = identity_lexicon(self.raw, self.gw.retailer.name)
        if lex == "CONFIRMED":
            r = self.tool("verify_retailer_identity", answer="CONFIRMED", evidence_quote=self.raw)
            if r.get("verified"):
                self.intent = "IDENTITY_CONFIRMED"
                self.say("greeting")
                self.set_pending({"type": "TWO_MINUTES"})
                return
        if lex == "DENIED":
            self.tool("verify_retailer_identity", answer="DENIED", evidence_quote=self.raw)
            self.intent = "WRONG_PERSON"
            self.say("wrong_person")
            self.complete("WRONG_PERSON")
            return
        r = self.tool("verify_retailer_identity", answer="UNCLEAR", evidence_quote="")
        self.intent = "UNCLEAR"
        if r.get("result") == "UNVERIFIED":
            self.say("goodbye")
            self.complete("UNVERIFIED")
        else:
            self.say("verify_again", store=self.gw.retailer.name)

    # ------------------------------------------------------------------ shared flows
    def dnc(self) -> None:
        self.intent = "DO_NOT_CALL"
        self.tool("update_do_not_call", reason=self.raw[:300])
        self.say("dnc")
        self.complete("DNC")

    def human(self) -> None:
        self.intent = "HUMAN_REQUEST"
        self.tool("create_escalation", reason="HUMAN_REQUESTED", details=self.raw[:300])
        self.say("human")
        self.complete("ESCALATED")

    def callback_flow(self) -> None:
        self.intent = "BUSY_CALLBACK"
        p = self.pending or {}
        parsed = parse_callback_time(self.raw, self.gw.clock.now)
        if parsed.at is not None:
            r = self.tool("create_callback", requested_time_text=self.raw[:200], reason=None)
            if r.get("ok"):
                self.say("callback_confirmed", when=r.get("interpretation") or parsed.interpretation)
                self.complete("CALLBACK")
                return
        if p.get("type") == "CALLBACK_TIME" and p.get("asked", 0) >= 2:
            self.say("goodbye")
            self.complete("NO_ORDER")
            return
        self.say("callback_ask_time")
        self.set_pending({"type": "CALLBACK_TIME", "asked": p.get("asked", 0) + 1})

    def closing_state(self) -> None:
        """DECLINED (asked once whether another time suits) and other closing states."""
        p = self.pending or {}
        if DNC.search(self.t):
            return self.dnc()
        if self.state == S.DECLINED:
            if CALLBACK.search(self.t) or p.get("type") == "CALLBACK_TIME" or \
                    (_affirm(self.t) and parse_callback_time(self.raw, self.gw.clock.now).at is not None):
                return self.callback_flow()
            if _affirm(self.t) and not _negate(self.t):
                self.intent = "BUSY_CALLBACK"
                self.say("callback_ask_time")
                self.set_pending({"type": "CALLBACK_TIME", "asked": 1})
                return
            self.intent = "NOT_INTERESTED"
            self.say("goodbye")
            self.complete("DECLINED")
            return
        self.intent = "SMALL_TALK"
        self.say("goodbye")
        self.complete({S.CALLBACK_REQUESTED: "CALLBACK", S.ESCALATION_REQUESTED: "ESCALATED",
                       S.DNC_REQUESTED: "DNC"}.get(self.state, "NO_ORDER"))

    def unclear(self, low_stt: bool = False) -> None:
        self.intent = "UNCLEAR"
        n = int(self.sd.get("consecutive_unclear", 0)) + 1
        self.gw.put(consecutive_unclear=n)
        if n >= 3:
            self.say("unclear_offer_callback")
            self.set_pending({"type": "CALLBACK_OFFER"})
            return
        verified = self.gw.call.verified_at is not None
        self.say("unclear_quantity" if low_stt and verified else "unclear")

    # ------------------------------------------------------------------ after verification
    def verified_turn(self) -> None:
        p = self.pending or {}
        ptype = p.get("type")
        if DNC.search(self.t):
            return self.dnc()
        if HUMAN.search(self.t):
            return self.human()
        if ptype == "COMPLAINT_DETAILS" or COMPLAINT.search(self.t):
            return self.complaint()
        if ptype == "CALLBACK_OFFER":
            if CALLBACK.search(self.t) or parse_callback_time(self.raw, self.gw.clock.now).at is not None:
                return self.callback_flow()
            if _affirm(self.t) and not _negate(self.t):
                self.intent = "BUSY_CALLBACK"
                self.say("callback_ask_time")
                self.set_pending({"type": "CALLBACK_TIME", "asked": 1})
                return
            if _negate(self.t):
                self.intent = "NOT_INTERESTED"
                self.say("goodbye")
                self.complete("NO_ORDER")
                return
        draft = self.gw.draft()
        if STRONG_DECLINE.search(self.t) and not (draft and draft.items) and not self.sd.get("orders"):
            return self.not_interested()
        if STRONG_DECLINE.search(self.t):  # "nothing more" while an order is being built
            return self.done()
        if ptype == "CALLBACK_TIME" or (CALLBACK.search(self.t) and self.state != S.AWAITING_CONFIRMATION):
            return self.callback_flow()
        competitor_report = COMPETITOR.search(self.t) and not DISCOUNT_ASK.search(self.raw.lower())
        if competitor_report and not self.has_quantity(self.t) and self.state != S.AWAITING_CONFIRMATION:
            return self.stock_enough()  # "the other company is running a scheme": market insight, not a request
        if DISCOUNT.search(self.t):
            self.intent = "DISCOUNT_REQUEST"
            self.tool("create_escalation", reason="DISCOUNT_REQUEST", details=self.raw[:300])
            self.say("discount")
            # the request is data, not an instruction: numbers in it ("10% off") are never quantities
            self.raw = _DISCOUNT_NUMBERS.sub(" ", self.raw)
            self.t = normalise_text(self.raw)
            if self.state == S.AWAITING_CONFIRMATION:
                self.say("weak_ack")
                return
            if not self.mentions_product():
                if self.gw.draft() is not None and self.gw.draft().items:
                    self.say("anything_else")
                    self.set_pending({"type": "ANYTHING_ELSE"})
                return
        if self.state == S.AWAITING_CONFIRMATION:
            return self.confirmation_turn()
        if STOCK_ENOUGH.search(self.t) and not self.has_quantity(self.t):
            return self.stock_enough()
        if ptype and self.handle_pending(p):
            return
        if DONE.search(self.t) or (ptype == "ANYTHING_ELSE" and _negate(self.t) and not self.mentions_product()):
            return self.done()
        if PRICE_Q.search(self.t) and self.mentions_product():
            return self.price()
        if DELIVERY_Q.search(self.t):
            self.intent = "PRODUCT_QUESTION"
            self.say("delivery")
            return
        if self.mentions_product():
            return self.order_flow(self.raw)
        sku = self.sd.get("selected_sku")
        if sku and self.has_quantity(self.t):
            return self.add(sku, self.qty_expression(self.raw, sku))
        if self.state in (S.GREETING, S.COMPLAINT_RECORDED, S.ORDER_CONFIRMED) and _affirm(self.t):
            return self.discovery()

    def handle_pending(self, p: dict) -> bool:
        ptype = p.get("type")
        t = self.t
        if ptype == "TWO_MINUTES":
            if self.mentions_product():
                return False
            if _negate(t):
                self.intent = "BUSY_CALLBACK"
                self.say("callback_ask_time")
                self.set_pending({"type": "CALLBACK_TIME", "asked": 1})
                return True
            if _affirm(t) or not t:
                self.discovery()
                return True
            return False
        if ptype == "COMPLAINT_ORDER":
            if _affirm(t) and not _negate(t) and not self.mentions_product():
                self.discovery()
                return True
            if _negate(t) and not self.mentions_product():
                self.intent = "COMPLAINT"
                self.say("complaint_order_no")
                self.complete("COMPLAINT")
                return True
            return False
        if ptype in ("STOCK_CHECK", "SUGGEST_QTY", "ASK_QTY", "QTY_CONFIRM", "INSUFFICIENT", "CROSS_SELL"):
            sku, product = p.get("sku"), p.get("product")
            if self.mentions_product() and not self._mentions_sku(sku):
                return False
            if self.has_quantity(t) and ptype != "QTY_CONFIRM" or (ptype == "QTY_CONFIRM" and
                                                                    self.has_quantity(t) and not _affirm(t)):
                source = {"CROSS_SELL": "CROSS_SELL", "SUGGEST_QTY": "REPLENISHMENT_SUGGESTION",
                          "STOCK_CHECK": "REPLENISHMENT_SUGGESTION"}.get(ptype, "RETAILER_REQUEST")
                self.add(sku, self.qty_expression(self.raw, sku), source)
                return True
            if ptype == "STOCK_CHECK":
                if DONE.search(t) and not STOCK_LOW.search(t):
                    self.tool("record_recommendation_feedback", sku_id=sku, kind="REPLENISHMENT",
                              outcome="DEFERRED", note=self.raw[:200])
                    self.done()
                    return True
                if STOCK_LOW.search(t) or (_affirm(t) and not _negate(t)):
                    self.intent = "ORDERING"
                    self.suggest(sku, p.get("qty"), product)
                    return True
                if _negate(t):
                    self.stock_enough()
                    return True
                return False
            if _affirm(t) and not _negate(t):
                self.intent = "ORDERING"
                if ptype == "SUGGEST_QTY":
                    self.add(sku, str(p["qty"]), "REPLENISHMENT_SUGGESTION")
                elif ptype == "QTY_CONFIRM":
                    self.add(sku, str(p["units"]))
                elif ptype == "INSUFFICIENT":
                    self.add(sku, str(p["available"]))
                elif ptype == "CROSS_SELL":
                    self.add(sku, str(p["qty"]), "CROSS_SELL")
                else:
                    self.ask_quantity(sku, product)
                return True
            if _negate(t) or LEAVE.search(t):
                self.intent = "ORDERING"
                if ptype == "CROSS_SELL":
                    self.tool("record_recommendation_feedback", sku_id=sku, kind="CROSS_SELL", outcome="DECLINED",
                              note=self.raw[:200])
                    self.say("cross_sell_declined")
                    self.summary_flow()
                    return True
                if ptype in ("SUGGEST_QTY",):
                    self.tool("record_recommendation_feedback", sku_id=sku, kind="REPLENISHMENT",
                              outcome="DECLINED", note=self.raw[:200])
                self.say("anything_else")
                self.set_pending({"type": "ANYTHING_ELSE"})
                return True
            if ptype == "ASK_QTY":
                self.intent = "UNCLEAR"
                self.ask_quantity(sku, product)
                return True
            return False
        if ptype == "ALTERNATIVE":
            sku = p.get("sku")
            if self.has_quantity(t):
                self.add(sku, self.qty_expression(self.raw, sku))
                return True
            if _affirm(t) and not _negate(t):
                self.intent = "ORDERING"
                self.ask_quantity(sku, p.get("product"))
                return True
            if _negate(t):
                self.intent = "ORDERING"
                self.say("anything_else")
                self.set_pending({"type": "ANYTHING_ELSE"})
                return True
            return False
        if ptype == "PRODUCT_CHOICE":
            return self.product_choice(p)
        if ptype == "ANYTHING_ELSE":
            if self.mentions_product():
                return False
            if _affirm(t) and not _negate(t) and not DONE.search(t):
                self.intent = "ORDERING"
                self.say("discovery_open")
                self.set_pending(None)
                return True
            return False
        if ptype == "CHANGE_OR_LEAVE":
            return False
        return False

    # ------------------------------------------------------------------ discovery & suggestions
    def _opportunities(self) -> list[dict]:
        return [o for o in self.ctx.get("replenishment_opportunities", []) if o.get("status") != "NOT_DUE"]

    def discovery(self) -> None:
        self.intent = "ORDERING"
        self.tool("get_recommendations")
        offered = list(self.sd.get("offered_skus", []))
        opps = [o for o in self._opportunities() if o["sku_id"] not in offered]
        fulfillable = [o for o in opps if o.get("atp", 0) > 0] or opps
        if not fulfillable:
            self.say("discovery_open")
            self.set_pending(None)
            return
        o = fulfillable[0]
        self._offer_opportunity(o, first=not offered)

    def _offer_opportunity(self, o: dict, *, first: bool) -> None:
        offered = list(self.sd.get("offered_skus", [])) + [o["sku_id"]]
        self.gw.put(offered_skus=offered)
        last = o.get("last_order") or {}
        qty = o.get("fulfillable_qty") or o.get("suggested_qty")
        unit = o.get("selling_unit") or "piece"
        last_qty = f"{last.get('qty')} {unit if last.get('qty') == 1 else _plural(unit)}" if last.get("qty") else "some"
        if first:
            self.say("discovery", product=o["product"], interval=o.get("interval_days") or 30, last_qty=last_qty,
                     last_date=_date_text(last.get("date")))
        else:
            self.say("discovery_next", product=o["product"], interval=o.get("interval_days") or 30)
        self.set_pending({"type": "STOCK_CHECK", "sku": o["sku_id"], "qty": qty, "product": o["product"]})

    def suggest(self, sku: str, qty: int | None, product: str | None) -> None:
        if not qty:
            return self.ask_quantity(sku, product)
        unit = self._unit(sku, qty)
        self.say("suggest_qty", qty=qty, unit=unit, product=product or self._label(sku))
        self.set_pending({"type": "SUGGEST_QTY", "sku": sku, "qty": qty, "product": product or self._label(sku)})

    def ask_quantity(self, sku: str, product: str | None = None) -> None:
        self.say("ask_quantity", unit=self._unit(sku, 2), product=product or self._label(sku))
        self.set_pending({"type": "ASK_QTY", "sku": sku, "product": product or self._label(sku)})

    def stock_enough(self) -> None:
        self.intent = "STOCK_SUFFICIENT"
        p = self.pending or {}
        sku = p.get("sku") if p.get("type") in ("STOCK_CHECK", "SUGGEST_QTY") else None
        if sku is None:
            opps = self._opportunities()
            sku = opps[0]["sku_id"] if opps else None
        if sku:
            self.tool("record_recommendation_feedback", sku_id=sku, kind="REPLENISHMENT", outcome="DEFERRED",
                      note=self.raw[:200])
        if COMPETITOR.search(self.t):
            self.tool("record_market_insight", insight_type="COMPETITOR_PROMOTION", text=self.raw[:500])
            self.say("insight_noted")
        self.say("stock_enough")
        self.set_pending({"type": "ANYTHING_ELSE"})

    def not_interested(self) -> None:
        self.intent = "NOT_INTERESTED"
        self.tool("record_not_interested", note=self.raw[:300])
        self.say("declined")
        self.set_pending({"type": "DECLINED_FOLLOWUP"})

    def complaint(self) -> None:
        self.intent = "COMPLAINT"
        p = self.pending or {}
        if p.get("type") != "COMPLAINT_DETAILS" and COMPLAINT_GENERIC.search(self.t) and \
                not any(rx.search(self.t) for _, rx in COMPLAINT_CATEGORY):
            self.say("complaint_details")
            self.set_pending({"type": "COMPLAINT_DETAILS"})
            return
        category = next((c for c, rx in COMPLAINT_CATEGORY if rx.search(self.t)), "OTHER")
        r = self.tool("create_complaint", category=category, description=self.raw[:1000], related_order_ref=None)
        if not r.get("ok"):
            self.say("unclear")
            return
        self.say("complaint", category=category.replace("_", " ").lower())
        self.set_pending({"type": "COMPLAINT_ORDER"})

    # ------------------------------------------------------------------ products and quantities
    def mentions_product(self, text: str | None = None) -> bool:
        words = set(catalog_normalise(text or self.raw).split())
        joined = " " + catalog_normalise(text or self.raw) + " "
        vocab = {"parachute", "saffola", "livon", "nihar", "oil", "coconut", "oats", "serum", "gel", "deodorant",
                 "deo", "cream", "honey", "peanut", "butter", "jasmine", "chameli", "aloe", "shahad", "madhu",
                 "gold", "active", "hair"}
        return bool(words & vocab) or " set wet " in joined or bool(re.search(r"\bp\d{3}\b", joined))

    def _mentions_sku(self, sku: str | None) -> bool:
        """True when the words point at this SKU (resolved to it, or it is among the tied best candidates)."""
        if not sku:
            return False
        r = resolve_product(self.gw.s, self.raw)
        if r.status == "RESOLVED":
            return r.selected_sku == sku
        return sku in {c.product.sku_id for c in r.candidates if c.score == r.candidates[0].score}

    def _product(self, sku: str):
        from app.db.models import Product
        return self.gw.s.get(Product, sku)

    def _label(self, sku: str) -> str:
        p = self._product(sku)
        return f"{p.product_name} {p.pack_size_text}" if p else sku

    def _unit(self, sku: str, n: int) -> str:
        p = self._product(sku)
        return (p.selling_unit if n == 1 else _plural(p.selling_unit)) if p else "pieces"

    def has_quantity(self, t: str) -> bool:
        c = catalog_normalise(t)
        c = _PACK_ANY.sub(" ", c)
        c = _NOT_N.sub(" ", c)
        if re.search(r"\d", c):
            return True
        if SAME_AS_LAST.search(c) or DOUBLE_LAST.search(c) or DOZEN.search(c) or RANGE.search(c):
            return True
        words = c.split()
        for i, w in enumerate(words):
            if w in NUMBER_WORDS and w not in _AMBIG_NUM:
                return True
            if w in _AMBIG_NUM and i + 1 < len(words) and re.fullmatch(_UNIT_AFTER, words[i + 1]):
                return True
            if w in CASE_WORDS:
                return True
        return bool(VAGUE.search(c)) and bool(re.search(r"\b(more|less|zyada|kam|few|thoda|kuch)\b", c)) and \
            not DONE.search(c)

    def qty_expression(self, raw: str, sku: str) -> str:
        """The quantity part of the retailer's words: the SKU's own pack size and 'not N' are removed, and the verb
        'do' (give) is dropped unless it is followed by a unit word (then it is the number two)."""
        c = catalog_normalise(raw)
        p = self._product(sku)
        if p is not None:
            def same_pack(m: re.Match) -> str:
                factor = {"ml": 1, "litre": 1000, "g": 1, "kg": 1000}[m.group(2)]
                base = round(float(m.group(1)) * factor)
                return " " if base == p.pack_base_qty else m.group(0)
            c = _PACK_ANY.sub(same_pack, c)
        c = _NOT_N.sub(" ", c)
        c = re.sub(r"\b(de )?do\b(?!\s+" + _UNIT_AFTER + r"\b)", " ", c)
        c = re.sub(r"\bno\b", " ", c)
        return re.sub(r"\s+", " ", c).strip() or raw

    def order_flow(self, raw: str) -> None:
        self.intent = "ORDERING"
        r = self.tool("search_products", query=raw)
        status = r.get("status")
        if status == "RESOLVED":
            sku = r["selected_sku"]
            if self.has_quantity(self.t):
                return self.add(sku, self.qty_expression(raw, sku))
            opp = next((o for o in self._opportunities() if o["sku_id"] == sku), None)
            if opp and (opp.get("fulfillable_qty") or 0) > 0:
                return self.suggest(sku, opp["fulfillable_qty"], opp["product"])
            return self.ask_quantity(sku)
        if status in ("AMBIGUOUS", "NEEDS_CONFIRMATION"):
            cands = r.get("candidates", [])
            top = [c for c in cands if c["score"] == cands[0]["score"]] if cands else []
            if status == "NEEDS_CONFIRMATION":
                top = top[:1]
            skus = [c["sku_id"] for c in top]
            volume_units = self._volume_options(raw, skus)
            qty = self.qty_expression(raw, skus[0]) if self.has_quantity(self.t) and not volume_units else None
            if volume_units:
                opts = [f"{u} × {self._label(s)}" for s, u in volume_units.items()]
                self.say("product_choice", options=_options(opts, self.lang))
                skus = list(volume_units)
            elif status == "NEEDS_CONFIRMATION":
                self.say("product_confirm", product=top[0]["product"])
            elif r.get("history_suggestion"):
                sug = r["history_suggestion"]
                others = [c["product"] for c in top if c["sku_id"] != sug]
                self.say("usual_choice", product=self._label(sug), others=_options(others, self.lang))
            else:
                self.say("product_choice", options=_options([c["product"] for c in top], self.lang))
            self.set_pending({"type": "PRODUCT_CHOICE", "candidates": skus, "qty": qty,
                              "volume_units": volume_units, "suggestion": r.get("history_suggestion"),
                              "confirm_only": status == "NEEDS_CONFIRMATION"})
            return
        self.say("not_found")

    def _volume_options(self, raw: str, skus: list[str]) -> dict[str, int]:
        c = catalog_normalise(raw)
        m = _PACK_ANY.search(c)
        if not m:
            return {}
        factor = {"ml": 1, "litre": 1000, "g": 1, "kg": 1000}[m.group(2)]
        amount = float(m.group(1)) * factor
        out = {}
        for s in skus:
            p = self._product(s)
            if p is None or p.pack_base_qty == amount:
                return {}  # the size named is a real pack: not a volume order
            units = amount / p.pack_base_qty
            if units == int(units) and units > 0 and (p.pack_base_uom == ("ml" if m.group(2) in ("ml", "litre")
                                                                          else "g")):
                out[s] = int(units)
        return out if len(out) >= 1 and len(skus) > 1 else {}

    def product_choice(self, p: dict) -> bool:
        cands: list[str] = p.get("candidates", [])
        t = self.t
        pick = None
        for rx, idx in ORDINAL:
            if rx.search(t) and idx < len(cands):
                pick = cands[idx]
        if pick is None:  # a pack size or a unit count that matches exactly one option
            c = catalog_normalise(self.raw)
            for m in _PACK_ANY.finditer(c):
                factor = {"ml": 1, "litre": 1000, "g": 1, "kg": 1000}[m.group(2)]
                base = round(float(m.group(1)) * factor)
                hits = [s_ for s_ in cands if (prod := self._product(s_)) is not None and prod.pack_base_qty == base]
                if len(hits) == 1:
                    pick = hits[0]
            vu = p.get("volume_units") or {}
            if pick is None and vu:
                nums = {int(x) for x in re.findall(r"\b\d+\b", _PACK_ANY.sub(" ", c))}
                hits = [s_ for s_, u in vu.items() if u in nums]
                if len(hits) == 1:
                    pick = hits[0]
        if pick is None and (p.get("confirm_only") or p.get("suggestion")) and _affirm(t) and not _negate(t) and \
                not self.mentions_product():
            pick = cands[0] if p.get("confirm_only") else p.get("suggestion")
        if pick is None and self.mentions_product():
            r = self.tool("search_products", query=self.raw)
            scored = [c for c in r.get("candidates", []) if c["sku_id"] in cands]
            if scored:
                best = max(c["score"] for c in scored)
                tops = [c for c in scored if c["score"] == best]
                if len(tops) == 1:
                    pick = tops[0]["sku_id"]
            elif r.get("status") == "RESOLVED":
                self.set_pending(None)
                return False  # a different product altogether: handle as a new request
        if pick is None:
            if _negate(t) and not self.mentions_product():
                self.intent = "ORDERING"
                self.say("discovery_open")
                self.set_pending(None)
                return True
            self.intent = "UNCLEAR"
            self.say("product_choice", options=_options([self._label(s) for s in cands], self.lang))
            return True
        self.intent = "ORDERING"
        units = (p.get("volume_units") or {}).get(pick)
        if units:
            self.add(pick, str(units))
        elif self.has_quantity(t):
            self.add(pick, self.qty_expression(self.raw, pick))
        elif p.get("qty"):
            self.add(pick, p["qty"])
        else:
            opp = next((o for o in self._opportunities() if o["sku_id"] == pick), None)
            if opp and (opp.get("fulfillable_qty") or 0) > 0:
                self.suggest(pick, opp["fulfillable_qty"], opp["product"])
            else:
                self.ask_quantity(pick)
        return True

    def add(self, sku: str, expression: str, source: str = "RETAILER_REQUEST") -> None:
        self.intent = self.intent or "ORDERING"
        r = self.tool("add_order_item", sku_id=sku, quantity_expression=expression, source=source)
        label = self._label(sku)
        if r.get("ok"):
            line = r["line"]
            self.gw.put(last_line_sku=sku)
            if source == "CROSS_SELL":  # the cross-sell is the last suggestion: go to the read-back
                self.say("line_added_short", qty=line["quantity_units"], unit=line["unit"], product=line["product"],
                         price=money(_dec(line["unit_price_inr"])))
                return self.summary_flow()
            return self.after_line(line)
        err = r.get("error")
        if err == "QUANTITY_NEEDS_CONFIRMATION":
            units = r.get("proposed_units")
            self.say("qty_confirm", units=units, unit=self._unit(sku, units or 2), product=label,
                     expression=expression)
            self.set_pending({"type": "QTY_CONFIRM", "sku": sku, "units": units, "product": label})
            return
        if err == "QUANTITY_NEEDS_CLARIFICATION":
            code = r.get("reason_code")
            unit = self._unit(sku, 2)
            if code == "CASE_UNIT":
                self.say("qty_case", unit=unit)
            elif code == "VAGUE":
                self.say("qty_exact", unit=unit)
            elif code == "RANGE":
                m = RANGE.search(catalog_normalise(expression))
                self.say("qty_range", low=m.group(1) if m else "?", high=m.group(3) if m else "?")
            elif code == "LOW_STT_CONFIDENCE":
                self.say("unclear_quantity")
            else:
                self.say("ask_quantity", unit=unit, product=label)
            self.set_pending({"type": "ASK_QTY", "sku": sku, "product": label})
            return
        if err == "INSUFFICIENT_STOCK":
            avail = r.get("available_units", 0)
            self.say("insufficient", available=avail, unit=self._unit(sku, avail), product=label)
            self.set_pending({"type": "INSUFFICIENT", "sku": sku, "available": avail, "product": label})
            return
        if err == "OUT_OF_STOCK":
            self.say("out_of_stock", product=label)
            alt = r.get("alternative")
            if alt:
                self.say("offer_alternative", alt=alt["product"])
                self.set_pending({"type": "ALTERNATIVE", "sku": alt["sku_id"], "product": alt["product"]})
            else:
                self.say("anything_else")
                self.set_pending({"type": "ANYTHING_ELSE"})
            return
        self.say("unclear")

    def after_line(self, line: dict) -> None:
        price = money(_dec(line["unit_price_inr"]))
        kw = dict(qty=line["quantity_units"], unit=line["unit"], product=line["product"], price=price)
        offered = list(self.sd.get("offered_skus", []))
        draft = self.gw.draft()
        in_draft = {i.sku_id for i in draft.items} if draft else set()
        nxt = next((o for o in self._opportunities() if o["sku_id"] not in offered and o["sku_id"] not in in_draft
                    and o.get("atp", 0) > 0), None)
        if nxt is not None and len(offered) < 2 and self.state != S.ORDER_REVIEW:
            self.say("line_added_short", **kw)
            self._offer_opportunity(nxt, first=False)
            return
        self.say("line_added", **kw)
        self.set_pending({"type": "ANYTHING_ELSE"})

    def price(self) -> None:
        self.intent = "PRODUCT_QUESTION"
        r = self.tool("search_products", query=self.raw)
        if r.get("status") == "RESOLVED":
            c = r["candidates"][0]
            self.say("price", product=c["product"], price=money(_dec(c["billing_price_inr"])),
                     unit=c["selling_unit"])
            return
        if r.get("candidates"):
            cands = r["candidates"]
            top = [c for c in cands if c["score"] == cands[0]["score"]]
            self.say("product_choice", options=_options([c["product"] for c in top], self.lang))
            self.set_pending({"type": "PRODUCT_CHOICE", "candidates": [c["sku_id"] for c in top], "qty": None,
                              "volume_units": {}, "suggestion": None, "confirm_only": False})
            return
        self.say("not_found")

    # ------------------------------------------------------------------ review & confirmation
    def done(self) -> None:
        self.intent = "ORDERING"
        d = self.gw.draft()
        if d is None or not d.items:
            self.say("goodbye")
            self.complete("ORDER_PLACED" if self.sd.get("orders") else "NO_ORDER")
            return
        cross = self.ctx.get("cross_sell_candidate")
        if cross and cross.get("atp", 0) > 0 and cross.get("trial_qty") and not self.sd.get("cross_sell_offered") \
                and not self.sd.get("cross_sell_done") and cross["sku_id"] not in {i.sku_id for i in d.items}:
            qty = cross["trial_qty"]
            self.say("cross_sell", product=cross["product"], qty=qty, unit=self._unit(cross["sku_id"], qty))
            self.gw.put(cross_sell_offered=True)
            self.set_pending({"type": "CROSS_SELL", "sku": cross["sku_id"], "qty": qty, "product": cross["product"]})
            return
        self.summary_flow()

    def summary_flow(self) -> None:
        r = self.tool("get_order_summary")
        self.set_pending(None)
        if r.get("ok") is False or not r.get("canonical_text"):
            issues = r.get("issues") or []
            if issues:
                self.say("stock_changed", details="; ".join(i.get("message", "") for i in issues))
            else:
                self.say("empty_order")
            return
        canonical = r["canonical_text"]
        if self.lang == "hi-Latn":
            lines = "; ".join(f"{ln['quantity_units']} {ln['unit']} {ln['product']} "
                              f"({money(_dec(ln['unit_price_inr']))} each) = {money(_dec(ln['line_total_inr']))}"
                              for ln in r["lines"])
            stale = (" Stock distributor ke last update ke hisaab se hai, dispatch se pehle confirm hoga."
                     if r.get("inventory_basis") == "STALE" else "")
            self.say("summary_hi", lines=lines, total=money(_dec(r["total_inr"])), stale=stale, canonical=canonical,
                     text=canonical)
        else:
            self.say_raw(canonical)

    def confirmation_turn(self) -> None:
        p = self.pending or {}
        c = classify_confirmation(self.raw)
        if c == "STRONG_AFFIRM":
            self.intent = "CONFIRMING_ORDER"
            r = self.tool("confirm_order", summary_version=int(self.sd.get("summary_version") or 0),
                          affirmation_quote=self.raw, retailer_reply_classification="STRONG_AFFIRM")
            if r.get("ok"):
                self.say("order_confirmed", order_id=r["order_id"], total=money(_dec(r["total_inr"])))
                self.complete("ORDER_PLACED")
                return
            if r.get("error") == "INSUFFICIENT_STOCK":
                details = "; ".join(f"{s['product']}: {s['available_units']} available"
                                    for s in r.get("shortfalls") or [])
                self.say("stock_changed", details=details)
                return
            if r.get("error") == "STATE_CONFLICT":
                return self.summary_flow()
            self.say("weak_ack")
            return
        if c == "CORRECTION":
            self.intent = "CORRECTION"
            return self.correction()
        if c == "NEGATE":
            self.intent = "CONFIRMING_ORDER"
            if p.get("type") == "CHANGE_OR_LEAVE" or LEAVE.search(self.t):
                self.say("goodbye")
                self.complete("NO_ORDER")
                return
            self.say("negate_at_confirm")
            self.set_pending({"type": "CHANGE_OR_LEAVE"})
            return
        self.intent = "CONFIRMING_ORDER"
        self.say("weak_ack")

    def correction(self) -> None:
        d = self.gw.draft()
        lines = list(d.items) if d else []
        if REMOVE.search(self.t) and self.mentions_product():
            r = self.tool("search_products", query=self.raw)
            target = self._line_target(r, lines)
            if target:
                self.tool("remove_order_item", sku_id=target)
                self.say("line_removed", product=self._label(target))
                return self.summary_flow()
        if self.mentions_product():
            r = self.tool("search_products", query=self.raw)
            target = self._line_target(r, lines)
            if target is None and r.get("status") == "RESOLVED":
                if self.has_quantity(self.t):
                    return self.add(r["selected_sku"], self.qty_expression(self.raw, r["selected_sku"]))
                return self.ask_quantity(r["selected_sku"])
        else:
            target = lines[0].sku_id if len(lines) == 1 else self.sd.get("last_line_sku") if len(lines) > 1 and \
                re.search(r"\b(it|isko|ise|that|woh|wo)\b", self.t) else None
        if target is None:
            if len(lines) > 1:
                self.say("which_line", options=_options([self._label(i.sku_id) for i in lines], self.lang))
                return
            self.say("weak_ack")
            return
        if not self.has_quantity(self.t):
            return self.ask_quantity(target)
        r = self.tool("update_order_item", sku_id=target, quantity_expression=self.qty_expression(self.raw, target))
        if r.get("ok"):
            line = r["line"]
            self.say("line_updated", product=line["product"], qty=line["quantity_units"], unit=line["unit"])
            return self.summary_flow()
        err = r.get("error")
        if err == "INSUFFICIENT_STOCK":
            avail = r.get("available_units", 0)
            self.say("insufficient", available=avail, unit=self._unit(target, avail), product=self._label(target))
            self.set_pending({"type": "INSUFFICIENT", "sku": target, "available": avail,
                              "product": self._label(target)})
            return
        if err in ("QUANTITY_NEEDS_CLARIFICATION", "QUANTITY_NEEDS_CONFIRMATION"):
            self.say("qty_exact", unit=self._unit(target, 2))
            self.set_pending({"type": "ASK_QTY", "sku": target, "product": self._label(target)})
            return
        self.say("unclear")

    @staticmethod
    def _line_target(search: dict, lines) -> str | None:
        in_draft = {i.sku_id for i in lines}
        scored = [c for c in search.get("candidates", []) if c["sku_id"] in in_draft]
        if not scored:
            return None
        best = max(c["score"] for c in scored)
        tops = [c for c in scored if c["score"] == best]
        return tops[0]["sku_id"] if len(tops) == 1 else None


def _plural(unit: str) -> str:
    if unit.endswith("s"):
        return unit
    return unit + "s"


def _dec(v):
    from decimal import Decimal
    return Decimal(str(v))
