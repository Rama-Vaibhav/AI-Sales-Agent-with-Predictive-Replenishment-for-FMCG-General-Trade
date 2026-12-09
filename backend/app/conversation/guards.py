"""Output guards run on every agent reply before it is sent (docs/02 §2.5).

1. Disclosure   before verification, no products, quantities, prices or history
2. Discount     no discount / scheme promise; every rupee amount must have come from a tool result this call
3. Fidelity     a read-back must contain every line quantity and the total of the canonical summary
4. Shelf stock  no claim to know the retailer's own stock

A guard result lists the trips; the caller regenerates once (LLM) and then falls back to a template.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

BRANDS = ("parachute", "saffola", "livon", "set wet", "setwet", "nihar", "hair & care")
PRODUCT_WORDS = ("coconut oil", "oats", "serum", "hair gel", "deodorant", "hair cream", "honey", "peanut butter",
                 "edible oil", "jasmine", "aloe vera")
HISTORY_WORDS = (r"\blast order\b", r"\bprevious order\b", r"\byou usually\b", r"\busually take\b",
                 r"\bpichh?li baar\b", r"\bpichh?le order\b", r"\bpurchase history\b", r"\byour order history\b",
                 r"\blast time you\b")
QTY_UNITS = r"(pieces?|pcs|units?|packs?|bottles?|sachets?|litres?|liters?|ml|kg|g|packets?|jars?)"
_DISCOUNT_PROMISE = re.compile(
    r"\b(\d+(\.\d+)?\s*(%|percent|per cent|pratishat)|cashback|buy \d+ get|free (pieces?|units?|packs?|bottles?)|"
    r"special price|special rate|extra margin|scheme (chal|available|de|mil)|flat \d+|\d+\s*rupees? off|₹\s*\d+\s*off)",
    re.I)
_DISCOUNT_WORD = re.compile(r"\b(discount|chhoot|chhut|scheme|offer price|deal|kam kar (deti|dunga|dungi|denge))\b", re.I)
_NEGATION = re.compile(r"\b(not|no|cannot|can't|can not|unable|won't|nahi|nahin|na|isn't|don't|koi extra)\b", re.I)
_SHELF = [
    r"\byou(?:'re| are)\s+(?:out of|running (?:low|out)|low on|nearly out)\b",
    r"\byour (?:shelf|shelves|stock) (?:is|are|must be|will be)\b",
    r"\byou(?:'ve| have)\s+run out\b", r"\byou must be (?:out|low|running)\b",
    r"\byou (?:will|'ll) run out\b", r"\byou (?:don't|do not) have (?:any )?stock\b",
    r"\baapka stock (?:khatam|kam|nahi)\b", r"\baapke paas stock (?:nahi|khatam|kam)\b",
    r"\bstock khatam ho (?:gaya|chuka) (?:hai|hoga)\b",
]
_MONEY = re.compile(r"(?:₹|rs\.?|inr)\s*([\d,]+(?:\.\d{1,2})?)|([\d,]+(?:\.\d{1,2})?)\s*(?:rupees|rupaye|rupay|rs\b)",
                    re.I)


@dataclass
class GuardContext:
    verified: bool
    store_name: str = ""
    allowed_amounts: set[Decimal] = field(default_factory=set)  # prices/totals that came from tool results
    summary: dict | None = None  # canonical summary produced this turn (requires numeric fidelity)


@dataclass
class GuardResult:
    trips: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.trips

    def add(self, guard: str, message: str, **kw) -> None:
        self.trips.append({"guard": guard, "message": message, **kw})

    def feedback(self) -> str:
        return " ".join(f"[{t['guard']}] {t['message']}" for t in self.trips)


def ascii_digits(text: str) -> str:
    """Native Indic digits -> ASCII so numbers can be compared across scripts."""
    out = []
    for ch in text:
        if ch.isdigit() and not ch.isascii():
            try:
                out.append(str(unicodedata.digit(ch)))
                continue
            except (TypeError, ValueError):
                pass
        out.append(ch)
    return "".join(out)


def _amount(raw: str) -> Decimal | None:
    try:
        return Decimal(raw.replace(",", "")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None


def money_amounts(text: str) -> list[Decimal]:
    vals = []
    for m in _MONEY.finditer(ascii_digits(text)):
        a = _amount(m.group(1) or m.group(2))
        if a is not None:
            vals.append(a)
    return vals


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?।])\s+", text) if s.strip()]


def disclosure_guard(text: str, ctx: GuardContext, r: GuardResult) -> None:
    if ctx.verified:
        return
    low = text.lower()
    store = ctx.store_name.lower()
    scrubbed = low.replace(store, " ") if store else low
    if any(b in scrubbed for b in BRANDS) or any(w in scrubbed for w in PRODUCT_WORDS):
        r.add("DISCLOSURE", "Before identity is verified, do not mention any product or brand.")
    if any(re.search(p, scrubbed) for p in HISTORY_WORDS):
        r.add("DISCLOSURE", "Before identity is verified, do not mention order history.")
    if re.search(r"\d+\s*" + QTY_UNITS + r"\b", ascii_digits(scrubbed)) or money_amounts(scrubbed):
        r.add("DISCLOSURE", "Before identity is verified, do not mention quantities or prices.")


def discount_guard(text: str, ctx: GuardContext, r: GuardResult) -> None:
    if _DISCOUNT_PROMISE.search(text):
        r.add("DISCOUNT", "Never offer or mention a discount, percentage, scheme or free goods.")
    for s in _sentences(text):
        if _DISCOUNT_WORD.search(s) and not _NEGATION.search(s):
            r.add("DISCOUNT", "Discounts can only be declined ('I'm not able to offer any extra discount').")
            break
    allowed = ctx.allowed_amounts
    rounded = {x.to_integral_value() for x in allowed}
    for a in money_amounts(text):
        # exact, or a whole-rupee rounding of an allowed amount ("₹180" for ₹179.50); never invented paise
        if a not in allowed and not (a == a.to_integral_value() and a in rounded):
            r.add("PRICE", f"The amount ₹{a} did not come from a tool result; quote billing prices from tools only.",
                  amount=str(a))


def _contains_number(text: str, value: Decimal) -> bool:
    t = ascii_digits(text).replace(",", "")
    whole = int(value)
    candidates = {f"{value:.2f}", str(whole) if value == whole else f"{value.normalize()}"}
    if value != whole:
        candidates.add(f"{value:.2f}".rstrip("0"))
    return any(re.search(rf"(?<![\d.]){re.escape(c)}(?![\d])", t) for c in candidates)


def fidelity_guard(text: str, ctx: GuardContext, r: GuardResult) -> None:
    s = ctx.summary
    if not s or not s.get("ok"):
        return
    missing = []
    for line in s.get("lines", []):
        if not _contains_number(text, Decimal(line["quantity_units"])):
            missing.append(f"{line['quantity_units']} × {line['product']}")
    if not _contains_number(text, Decimal(s["total_inr"])):
        missing.append(f"total ₹{s['total_inr']}")
    if missing:
        r.add("FIDELITY", "The read-back must state every quantity and the total exactly: missing " +
              ", ".join(missing), missing=missing)


def shelf_guard(text: str, ctx: GuardContext, r: GuardResult) -> None:
    low = text.lower()
    if any(re.search(p, low) for p in _SHELF):
        r.add("SHELF_STOCK", "Never claim to know the retailer's own stock; ask how their stock is instead.")


def run_guards(text: str, ctx: GuardContext) -> GuardResult:
    r = GuardResult()
    for g in (disclosure_guard, discount_guard, fidelity_guard, shelf_guard):
        g(text, ctx, r)
    return r
