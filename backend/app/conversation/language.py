"""Per-turn language detection (docs/04 §4.7).

Unicode script ranges identify the Indic scripts; Bengali script with ৰ/ৱ is Assamese. Devanagari is Hindi unless the
call's language is Marathi (same script: the LLM's own language report settles it). Latin text is checked against a
romanised-Hindi lexicon to tell Hinglish from English.
"""
from __future__ import annotations

import re

LANGUAGE_NAMES = {
    "en": "English", "hi": "Hindi", "hi-Latn": "Hinglish (romanised Hindi)", "mr": "Marathi", "ta": "Tamil",
    "te": "Telugu", "kn": "Kannada", "ml": "Malayalam", "bn": "Bengali", "as": "Assamese", "gu": "Gujarati",
    "or": "Odia",
}
NAME_TO_CODE = {"english": "en", "hindi": "hi", "marathi": "mr", "tamil": "ta", "telugu": "te", "kannada": "kn",
                "malayalam": "ml", "bengali": "bn", "bangla": "bn", "assamese": "as", "gujarati": "gu",
                "odia": "or", "oriya": "or", "hinglish": "hi-Latn"}

_SCRIPTS = [  # (start, end, code)
    (0x0900, 0x097F, "hi"), (0x0980, 0x09FF, "bn"), (0x0A80, 0x0AFF, "gu"), (0x0B00, 0x0B7F, "or"),
    (0x0B80, 0x0BFF, "ta"), (0x0C00, 0x0C7F, "te"), (0x0C80, 0x0CFF, "kn"), (0x0D00, 0x0D7F, "ml"),
]
_ASSAMESE_MARKS = {"ৰ", "ৱ"}  # ৰ ৱ
HINGLISH = {
    "haan", "han", "haa", "nahi", "nahin", "nai", "hai", "hain", "kya", "bhai", "bhaiya", "ji", "chahiye", "karo",
    "kar", "kardo", "dena", "dijiye", "theek", "thik", "accha", "achha", "abhi", "baad", "mein", "kitna",
    "kitne", "wala", "wali", "aur", "bas", "pichhli", "pichli", "maal", "bhejo", "bhej", "kal", "aaj",
    "baje", "rakh", "rakho", "dukaan", "dukan", "paisa", "sasta", "zyada", "jyada", "thoda", "kuch", "matlab",
    "samajh", "bolo", "boliye", "haanji", "hoon", "hu", "raha", "rahi", "kaun", "kaise", "kab", "phir", "wapas",
    "chalega", "lena", "lenge", "denge", "darjan", "peti", "dabba", "ka", "ki", "ke", "ko",
    "bilkul", "zaroor", "sahi", "galat", "aaya", "aayi", "tel", "nariyal", "ghar", "mat", "karna",
    "khatam", "gaya", "gayi", "gaye", "hua", "hui", "tha", "thi", "aap", "aapka", "aapke", "mera", "mere", "meri",
    "hum", "humein", "hamein", "yeh", "ye", "woh", "wo", "isko", "usko", "bhi", "lekin", "sirf", "bahut", "saman",
    "chalo", "bataiye", "batao", "lijiye", "rakhiye", "karenge", "karunga", "karungi", "chahte", "jaldi", "dobara",
    "hisaab", "kaunsa", "kaunsi", "wahi", "pehle", "baje", "subah", "shaam", "kitni", "bolo", "suniye", "acha",
}
_WORD = re.compile(r"[a-z']+")


def script_language(text: str) -> str | None:
    counts: dict[str, int] = {}
    for ch in text:
        cp = ord(ch)
        for lo, hi, code in _SCRIPTS:
            if lo <= cp <= hi:
                counts[code] = counts.get(code, 0) + 1
                break
    if not counts:
        return None
    code = max(counts, key=counts.get)
    if code == "bn" and any(ch in _ASSAMESE_MARKS for ch in text):
        return "as"
    return code


# Hindi light-verb endings ("bhej do", "kar do", "de dijiye"): one of these marks a Hinglish sentence on its own.
_HINGLISH_VERB = re.compile(
    r"\b(bhej|bhejo|kar|karo|de|dedo|rakh|rakho|likh|likho|bata|batao|bol|lga|laga|lagao|chala|hata)"
    r"\s+(do|dijiye|dena|dijye|denge|lo|lijiye)\b")


# Replies that carry no language of their own: numbers, units, ok/yes/no.
_NEUTRAL = re.compile(
    r"[\s,.!?]*(?:(?:\d+|ok|okay|yes|no|done|pieces?|pcs|units?|packs?|bottles?|ml|g|kg|litres?|liters?|l)[\s,.!?]*)+")


# Brand, product and unit words from the catalogue: they appear in every language and say nothing about it.
_CATALOGUE_WORDS = frozenset("""
parachute saffola livon set wet nihar naturals coconut oil hair cream gel serum deodorant oats masala gold active
honey peanut butter advansed advanced jasmine aloe vera ml litre liter litres liters l g gm kg gram grams piece pieces
pcs pc pack packs packet packets bottle bottles unit units box boxes
""".split())


def detect_language(text: str, *, call_language: str | None = None) -> str:
    """Language code for one message: en, hi-Latn, hi, mr, ta, te, kn, ml, bn, as, gu, or."""
    code = script_language(text)
    if code is not None:
        if code == "hi" and call_language == "mr":
            return "mr"  # Devanagari on a Marathi call: keep Marathi unless the model reports otherwise
        if code == "bn" and call_language == "as":
            return "as"
        return code
    all_words = _WORD.findall(text.lower())
    if not all_words:
        return call_language or "en"
    # product names, numbers and units carry no language: "Parachute Coconut Oil 200 ml 5 piece chahiye" is Hinglish
    words = [w for w in all_words if w not in _CATALOGUE_WORDS and not w.isdigit()] or all_words
    hits = sum(1 for w in words if w in HINGLISH) + (2 if _HINGLISH_VERB.search(text.lower()) else 0)
    if hits >= 2 or (hits == 1 and len(words) <= 3):
        return "hi-Latn"
    if call_language and hits == 0 and _NEUTRAL.fullmatch(text.strip().lower()):
        return call_language  # "24 pieces", "ok", "12": no language signal, so keep the call's current language
    return "en"


def resolve_language(text: str, *, call_language: str | None, stt_language: str | None = None) -> str:
    """Language of a retailer message. Text in an Indic script decides by itself. Latin-script text from speech
    recognition (romanised output) takes the language the recogniser detected: romanised Tamil must not pass as
    English."""
    if stt_language is None or stt_language == "en" or script_language(text) is not None:
        return detect_language(text, call_language=call_language)
    if stt_language == "hi":
        return "hi-Latn"
    return stt_language


def code_for(language_name_or_code: str | None) -> str:
    if not language_name_or_code:
        return "en"
    v = language_name_or_code.strip()
    if v in LANGUAGE_NAMES:
        return v
    return NAME_TO_CODE.get(v.lower(), "en")


def name_of(code: str | None) -> str:
    return LANGUAGE_NAMES.get(code or "en", code or "English")


def rule_based_reply_language(code: str) -> str:
    """The offline engine speaks English and romanised Hindi only."""
    return "hi-Latn" if code in ("hi", "hi-Latn") else "en"
