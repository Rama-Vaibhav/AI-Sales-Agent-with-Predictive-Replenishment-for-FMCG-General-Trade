"""Classifies a retailer's reply to "Shall I place this order?" (docs/04 §4.6).

STRONG_AFFIRM  explicit yes ("yes, place it", "haan confirm kar do", "order kar dijiye")
WEAK_ACK       a bare acknowledgement ("ok", "theek hai", "hmm") -> ask a crisp yes/no, never order
NEGATE         no / cancel / wait
CORRECTION     a change is being requested (a number, "instead", "change", "but") -> re-read the summary
UNCLEAR        anything else

The deterministic lexicon covers English and romanised Hindi, plus yes / no / ok and "place the order" phrases in
the native scripts (and common romanised forms) of every workbook language. With the LLM
engine, the model's classification is combined with this one: an order needs BOTH to say STRONG_AFFIRM, or
the lexicon to say STRONG_AFFIRM when the model abstains. The lexicon can veto, never the reverse.
"""
from __future__ import annotations

import re
import unicodedata

# Latin-script entries are regular expressions; non-Latin entries are matched as whole words/phrases.
STRONG = [
    r"\byes\b", r"\byeah\b", r"\byep\b", r"\bhaan\b", r"\bhan\b", r"\bhaa\b", r"\bha ji\b",
    r"\bhaanji\b", r"\bji haan\b", r"\bji han\b", r"\bbilkul\b", r"\bpakka\b", r"\bzaroor\b", r"\bjaroor\b",
    r"\bconfirm(ed)?\b", r"\bplace (it|the order|order)\b", r"\bgo ahead\b", r"\bkar do\b", r"\bkardo\b",
    r"\bkar dijiye\b", r"\bkar dijie\b", r"\bkar dena\b", r"\bbhej do\b", r"\bbhej dijiye\b", r"\bdone\b",
    r"\bsure\b", r"\bdo it\b", r"\bbook (it|kar do)\b", r"\border kar\b", r"\bproceed\b", r"\bcorrect\b",
    r"\bsahi hai\b", r"\b(thik|theek) hai,? (confirm|order|bhej)", r"^(ho|hoy)\b", r"\baamaam\b", r"\bavunu\b",
    r"\bhoudu\b", r"\bathe\b", r"\bhyan\b", r"\baama\b",
    # "place / send the order" in romanised Tamil, Telugu, Kannada, Malayalam, Bengali, Gujarati, Marathi, Odia
    r"\border (podunga|podu|pannunga|pannidunga|pettandi|cheyandi|cheyyandi|maadi|madi|cheyyu|cheytholu|din|"
    r"dao|korun|kari do|karo|kara|aapo|apo|karantu|kariba)\b",
    r"\b(anuppunga|pampandi|kalisi|kalsi|ayakku|pathiye dao|pathiye din|mokli do|mokalo|pathva|pathav|pathaantu)\b",
    # Devanagari (Hindi / Marathi), Tamil, Telugu, Kannada, Malayalam, Bengali / Assamese, Gujarati, Odia
    "हाँ", "हां", "हा जी", "बिल्कुल", "पक्का", "कन्फर्म", "ऑर्डर कर", "भेज दो", "हो", "होय",
    "ஆமாம்", "ஆம்", "அனுப்புங்க", "అవును", "పంపండి", "ಹೌದು", "ಕಳುಹಿಸಿ", "അതെ", "അയച്ചോളൂ",
    "হ্যাঁ", "হ্যা", "হয়", "হয়", "পাঠান", "હા", "હાં", "મોકલો", "ହଁ", "ହଁ", "ପଠାନ୍ତୁ",
    # "place / send the order", native scripts
    "ऑर्डर कर दो", "ऑर्डर कर दीजिए", "भेज दीजिए", "कर दीजिए", "ऑर्डर करा", "पाठवा", "पाठवून द्या",
    "ஆமா", "ஆர்டர் போடுங்க", "ஆர்டர் போடு", "ஆர்டர் பண்ணுங்க", "போடுங்க", "உறுதி செய்யுங்க",
    "ఔను", "ఆర్డర్ పెట్టండి", "ఆర్డర్ చేయండి", "పెట్టండి",
    "ಆರ್ಡರ್ ಮಾಡಿ", "ಕಳಿಸಿ", "ಆರ್ಡರ್ ಕಳುಹಿಸಿ",
    "ഓർഡർ ചെയ്യൂ", "ഓർഡർ ചെയ്തോളൂ", "അയക്കൂ",
    "অর্ডার দিন", "অর্ডার করুন", "পাঠিয়ে দিন", "অৰ্ডাৰ দিয়ক", "পঠিয়াই দিয়ক",
    "ઓર્ડર કરો", "ઓર્ડર આપો", "મોકલી દો",
    "ଅର୍ଡର କରନ୍ତୁ", "ପଠାଇ ଦିଅନ୍ତୁ",
]
WEAK = [r"\bok\b", r"\bokay\b", r"\bokk+\b", r"\btheek hai\b", r"\bthik hai\b", r"\bhmm+\b", r"\bachh?a\b",
        r"\bfine\b", r"\balright\b", r"\bchalo\b", r"\bhm\b", r"\buh+\b", r"\bri+ght\b", r"\bsari\b", r"\bsare\b",
        "ठीक है", "अच्छा", "ठीक आहे", "சரி", "సరే", "ಸರಿ", "ശരി", "ঠিক আছে", "બરાબર", "ઠીક છે", "ଠିକ ଅଛି"]
NEGATE = [r"\bno\b", r"\bnope\b", r"\bnahi\b", r"\bnahin\b", r"\bnai\b", r"\bna\b", r"\bmat\b", r"\bcancel\b",
          r"\bruko\b", r"\bwait\b", r"\bdon'?t\b", r"\bdo not\b", r"\bnot now\b", r"\babhi nahi\b",
          r"\brehne do\b", r"\bstop\b", r"\bhold\b", r"\billai\b", r"\bvendaam\b", r"\bvaddu\b", r"\bbeda\b",
          "नहीं", "नही", "मत", "रुको", "कैंसिल", "नाही", "नको", "இல்லை", "வேண்டாம்", "లేదు", "వద్దు", "ಇಲ್ಲ", "ಬೇಡ",
          "ഇല്ല", "വേണ്ട", "না", "নহয়", "নালাগে", "ના", "નથી", "ନା", "ନାହିଁ"]
CORRECTION = [r"\binstead\b", r"\bchange\b", r"\bbadal\b", r"\bbadlo\b", r"\bmake it\b", r"\bbut\b", r"\blekin\b",
              r"\bpar\b", r"\bkam kar\b", r"\bzyada kar\b", r"\bremove\b", r"\bhata\b", r"\badd\b", r"\baur\b",
              r"\bwrong\b", r"\bgalat\b", r"\bnot \d+", r"\bplus\b", r"\bminus\b", r"\bextra\b",
              "लेकिन", "बदल", "गलत", "ஆனால்", "కానీ", "ಆದರೆ", "പക്ഷേ", "কিন্তু", "પણ", "କିନ୍ତୁ"]
_NUMBER = re.compile(r"[\d०-९]|\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|ek|"
                     r"teen|char|paanch|chhe|saat|aath|nau|das|dus|barah|pandrah|bees|dozen|darjan)\b")


def normalise_text(text: str) -> str:
    t = unicodedata.normalize("NFC", text).lower()
    # drop punctuation and symbols only: Indic vowel signs and viramas are combining marks and must stay
    t = "".join(" " if unicodedata.category(ch)[0] in "PS" and ch != "'" else ch for ch in t)
    return re.sub(r"\s+", " ", t).strip()


def _any(patterns: list[str], text: str) -> bool:
    padded = f" {text} "
    for p in patterns:
        if p.isascii():
            if re.search(p, text):
                return True
        elif f" {p} " in padded:  # Indic scripts: whole-word match (combining marks break regex \b)
            return True
    return False


def classify_confirmation(text: str) -> str:
    t = normalise_text(text)
    if not t:
        return "UNCLEAR"
    if _NUMBER.search(t) or _any(CORRECTION, t):
        return "CORRECTION"
    if _any(NEGATE, t):
        return "NEGATE"
    if _any(STRONG, t):
        return "STRONG_AFFIRM"
    if _any(WEAK, t):
        return "WEAK_ACK"
    return "UNCLEAR"


def quote_in_message(quote: str, message: str) -> bool:
    """The affirmation the model cites must appear verbatim (after normalisation) in the retailer's message."""
    q, m = normalise_text(quote), normalise_text(message)
    return bool(q) and q in m


def combine(lexicon: str, model: str | None) -> str:
    """The lexicon can veto the model; the model alone can never create a STRONG_AFFIRM."""
    if lexicon == "STRONG_AFFIRM" and model in (None, "STRONG_AFFIRM"):
        return "STRONG_AFFIRM"
    if lexicon == "STRONG_AFFIRM":
        return model or "UNCLEAR"
    if lexicon == "UNCLEAR" and model == "STRONG_AFFIRM":
        return "WEAK_ACK"  # model sees a yes in a language the lexicon does not cover: ask once more, crisply
    return lexicon
