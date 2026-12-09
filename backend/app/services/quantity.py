"""Quantity normalisation (docs/04 §4.5). Deterministic; never guesses.

Every result keeps the retailer's original expression, the interpretation and the normalised units.
Box / case / carton have no definition in the data, so they are never converted (CS07). Vague amounts
("a few more", "thoda zyada") and ranges are clarified (CS11). Volume or weight is converted with the
SKU's own pack size and must be confirmed back. Low speech-recognition confidence means "please repeat".
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

NUMBER_WORDS = {
    # English
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "twentyfive": 25, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
    # Hindi (romanised)
    "ek": 1, "do": 2, "teen": 3, "tin": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6, "che": 6,
    "chah": 6, "chhah": 6, "saat": 7, "sat": 7, "aath": 8, "ath": 8, "nau": 9, "das": 10, "dus": 10,
    "gyarah": 11, "gyara": 11, "barah": 12, "bara": 12, "terah": 13, "tera": 13, "chaudah": 14, "chauda": 14,
    "pandrah": 15, "pandra": 15, "solah": 16, "sola": 16, "satrah": 17, "satra": 17, "atharah": 18, "athara": 18,
    "unnis": 19, "unees": 19, "bees": 20, "bis": 20, "pachees": 25, "pachis": 25, "tees": 30, "tis": 30,
    "chalis": 40, "chaalis": 40, "pachas": 50, "pachaas": 50, "sau": 100,
}
DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
PIECE_WORDS = {"piece", "pieces", "pc", "pcs", "peice", "piece.", "bottle", "bottles", "botal", "packet", "packets",
               "pack", "packs", "sachet", "sachets", "pouch", "pouches", "unit", "units", "nos", "no", "jar", "jars",
               "tin", "tins", "tube", "tubes", "can", "cans", "dabbi", "item", "items", "pis", "peace"}
CASE_WORDS = {"box", "boxes", "carton", "cartons", "case", "cases", "peti", "petti", "dabba", "dabbe", "dibba",
              "crate", "crates", "bundle", "bundles", "outer", "outers", "master", "patti", "lot"}
VOLUME_UNITS = {"ml": ("ml", 1), "litre": ("ml", 1000), "litres": ("ml", 1000), "liter": ("ml", 1000),
                "liters": ("ml", 1000), "ltr": ("ml", 1000), "ltrs": ("ml", 1000), "l": ("ml", 1000),
                "g": ("g", 1), "gm": ("g", 1), "gms": ("g", 1), "gram": ("g", 1), "grams": ("g", 1),
                "kg": ("g", 1000), "kgs": ("g", 1000), "kilo": ("g", 1000)}
SAME_AS_LAST = re.compile(r"\b(same as (last|previous)( time| order)?|same quantity|same (qty|amount)|last time jitna|"
                          r"pichh?li baar (jitna|jitne|wala|jaisa)|pichh?le baar (jitna|jitne)|utna hi|utne hi|wahi quantity|"
                          r"jitna pichh?li baar|same again|repeat (the )?(last|previous) order)\b")
DOUBLE_LAST = re.compile(r"\b(double( the)?( last| previous)?( order| time)?|dugna|do ?guna|twice( the)?( last)?)\b")
VAGUE = re.compile(r"\b(few|a few|some|kuch|thoda|thodi|thode|zyada|jyada|more than|less than|kam|around|approx|"
                   r"approximately|about|lagbhag|karib|kareeb|enough|bahut|several|many|couple)\b")
RANGE = re.compile(r"(\d+)\s*(-|to|se|or|ya|–)\s*(\d+)")
DOZEN = re.compile(r"\b(half a dozen|half dozen|aadha darjan|adha darjan|aadhi darjan|(\w+)\s+(dozen|darjan|darzan)|"
                   r"dozen|darjan|darzan)\b")
DIGITS = re.compile(r"\d+(?:\.\d+)?")


@dataclass
class QuantityResult:
    status: str  # OK | CONFIRM | CLARIFY | INVALID
    units: int | None
    original_expression: str
    interpretation: str
    reason_code: str | None = None
    question: str | None = None

    @property
    def usable(self) -> bool:
        return self.status in ("OK", "CONFIRM") and self.units is not None and self.units > 0

    def as_dict(self) -> dict:
        return {"status": self.status, "units": self.units, "original_expression": self.original_expression,
                "interpretation": self.interpretation, "reason_code": self.reason_code, "question": self.question}


def _clean(text: str) -> str:
    t = text.translate(DEVANAGARI_DIGITS).lower()
    t = re.sub(r"(\d)\s*(ml|l|ltr|ltrs|litres?|liters?|g|gm|gms|grams?|kg|kgs|kilo|pcs|pc)\b", r"\1 \2", t)
    return re.sub(r"[^\w\s.\-–]", " ", t)


def _unit_word(product_unit: str, n: int) -> str:
    unit = product_unit or "piece"
    if n == 1:
        return unit
    if unit.endswith("pack"):
        return unit + "s"
    if unit == "sachet":
        return "sachets"
    return unit + "s" if not unit.endswith("s") else unit


def _find_number(words: list[str]) -> tuple[int | None, int | None]:
    """First number in the words (digits or a number word) and its index."""
    for i, w in enumerate(words):
        if DIGITS.fullmatch(w):
            val = Fraction(w)
            return (int(val) if val.denominator == 1 else None), i
        if w in NUMBER_WORDS:
            return NUMBER_WORDS[w], i
    return None, None


def normalise_quantity(expression: str, *, selling_unit: str = "piece", pack_base_qty: int | None = None,
                       pack_base_uom: str | None = None, pack_label: str | None = None,
                       last_qty: int | None = None, stt_confidence: float | None = None,
                       min_stt_confidence: float = 0.6) -> QuantityResult:
    original = expression.strip()
    t = _clean(original)
    words = t.split()
    R = lambda status, units, interp, code=None, q=None: QuantityResult(status, units, original, interp, code, q)  # noqa: E731

    if stt_confidence is not None and stt_confidence < min_stt_confidence:
        return R("CLARIFY", None, "speech recognition was unsure", "LOW_STT_CONFIDENCE",
                 "Sorry, I didn't catch the quantity clearly. Could you repeat how many you need?")
    if not words:
        return R("CLARIFY", None, "no quantity given", "MISSING", "How many would you like?")

    if SAME_AS_LAST.search(t):
        if not last_qty:
            return R("CLARIFY", None, "no previous order quantity on record", "NO_LAST_ORDER",
                     "I don't have a previous quantity for this product. How many would you like?")
        return R("OK", last_qty, f"same as last time = {last_qty} {_unit_word(selling_unit, last_qty)}")
    if DOUBLE_LAST.search(t):
        if not last_qty:
            return R("CLARIFY", None, "no previous order quantity on record", "NO_LAST_ORDER",
                     "I don't have a previous quantity for this product. How many would you like?")
        return R("OK", 2 * last_qty, f"double the last order ({last_qty}) = {2 * last_qty} "
                 f"{_unit_word(selling_unit, 2 * last_qty)}")
    if RANGE.search(t):
        m = RANGE.search(t)
        return R("CLARIFY", None, f"range {m.group(1)}-{m.group(3)}", "RANGE",
                 f"Should I put {m.group(1)} or {m.group(3)}? Please tell me one number.")
    if any(w in CASE_WORDS for w in words):
        word = next(w for w in words if w in CASE_WORDS)
        return R("CLARIFY", None, f"'{word}' has no defined piece count in our data; not converted", "CASE_UNIT",
                 f"How many {_unit_word(selling_unit, 2)} would that be? I can only take the order in "
                 f"{_unit_word(selling_unit, 2)}.")

    m = DOZEN.search(t)
    if m:
        phrase = m.group(0)
        if phrase.startswith(("half", "aadha", "adha", "aadhi")):
            return R("OK", 6, f"half a dozen = 6 {_unit_word(selling_unit, 6)}")
        mult = 1
        if m.group(2):
            w = m.group(2)
            mult = int(w) if w.isdigit() else NUMBER_WORDS.get(w)
            if mult is None:
                return R("CLARIFY", None, f"unclear dozen count '{phrase}'", "UNCLEAR",
                         "How many dozen, or how many pieces?")
        n = 12 * mult
        return R("OK", n, f"{mult} dozen = {n} {_unit_word(selling_unit, n)}")

    if VAGUE.search(t):
        return R("CLARIFY", None, "vague amount", "VAGUE",
                 "Could you tell me the exact number of pieces you'd like?")

    num, idx = _find_number(words)
    nxt = words[idx + 1] if idx is not None and idx + 1 < len(words) else None
    if num is None and idx is not None and nxt not in VOLUME_UNITS:
        return R("CLARIFY", None, "fractional count", "FRACTION", "How many whole pieces would you like?")
    if idx is None:
        return R("CLARIFY", None, "no number found", "MISSING", "How many would you like?")
    if num is not None and num <= 0:
        return R("INVALID", None, "quantity must be at least 1", "NON_POSITIVE", "How many would you like?")

    if nxt in VOLUME_UNITS:
        base_uom, factor = VOLUME_UNITS[nxt]
        raw_num = Fraction(words[idx]) if DIGITS.fullmatch(words[idx]) else Fraction(num)
        if raw_num <= 0:
            return R("INVALID", None, "quantity must be positive", "NON_POSITIVE", "How many would you like?")
        amount = raw_num * factor
        if pack_base_qty is None or pack_base_uom is None:
            return R("CLARIFY", None, f"{words[idx]} {nxt} given as volume/weight; pack not chosen", "PACK_NEEDED",
                     "Which pack size would you like?")
        if base_uom != pack_base_uom:
            return R("CLARIFY", None, f"{nxt} does not apply to this product", "UOM_MISMATCH",
                     f"This product is sold in {pack_label or 'packs'}. How many would you like?")
        packs = amount / pack_base_qty
        if packs.denominator != 1:
            return R("CLARIFY", None, f"{words[idx]} {nxt} is not a whole number of {pack_label or 'packs'}",
                     "NON_INTEGER_PACKS", f"That doesn't make a whole number of {pack_label or 'packs'}. "
                     f"How many {_unit_word(selling_unit, 2)} would you like?")
        n = int(packs)
        return R("CONFIRM", n, f"{words[idx]} {nxt} = {n} × {pack_label or 'pack'}", "VOLUME_CONVERTED",
                 f"That's {n} × {pack_label or 'this pack'} ({words[idx]} {nxt}), right?")
    if nxt in PIECE_WORDS or nxt is None or nxt in {"de", "dena", "do", "dijiye", "chahiye", "bhej", "send",
                                                    "please", "and", "aur", "only", "hi", "bas", "ka", "ke", "ki"}:
        return R("OK", num, f"{num} {_unit_word(selling_unit, num)}")
    return R("OK", num, f"{num} {_unit_word(selling_unit, num)} (number taken as selling units)")


def volume_options(expression: str, packs: list[tuple[str, int, str, str]]) -> list[dict]:
    """For a volume like '10 litres' and several candidate packs (sku, base_qty, base_uom, label),
    the whole-pack options. Used to ask '10 x 1-litre packs or 2 x 5-litre packs?'."""
    t = _clean(expression).split()
    num, idx = _find_number(t)
    if num is None or idx is None or idx + 1 >= len(t) or t[idx + 1] not in VOLUME_UNITS:
        return []
    base_uom, factor = VOLUME_UNITS[t[idx + 1]]
    amount = (Fraction(t[idx]) if DIGITS.fullmatch(t[idx]) else Fraction(num)) * factor
    out = []
    for sku, qty, uom, label in packs:
        if uom == base_uom and qty and (amount / qty).denominator == 1:
            out.append({"sku_id": sku, "units": int(amount / qty), "pack": label})
    return out
