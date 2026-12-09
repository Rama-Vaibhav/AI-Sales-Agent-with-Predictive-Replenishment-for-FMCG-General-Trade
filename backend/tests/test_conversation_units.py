"""Unit tests for the conversation layer's deterministic parts: language detection, output guards and the
identity check. These run on every reply whichever engine produced it."""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.conversation.guards import GuardContext, run_guards
from app.conversation.language import detect_language, rule_based_reply_language
from app.conversation.tools import identity_lexicon


# --------------------------------------------------------------------------- language
@pytest.mark.parametrize("text,call_lang,expected", [
    ("Parachute 500ml 2 boxes bhej do", None, "hi-Latn"),
    ("stock khatam ho gaya", None, "hi-Latn"),
    ("nahi, 15 kar do", None, "hi-Latn"),
    ("haan", None, "hi-Latn"),
    ("call me later", None, "en"),            # "me" is not read as Hindi
    ("do it later", None, "en"),
    ("Send 10 Parachute please", None, "en"),
    ("मुझे दस पैक चाहिए", None, "hi"),
    ("मला दहा पॅक पाहिजेत", "mr", "mr"),         # Devanagari on a Marathi call stays Marathi
    ("எனக்கு பத்து பாக்கெட் வேண்டும்", None, "ta"),
    ("నాకు పది ప్యాకెట్లు కావాలి", None, "te"),
    ("আমাক দহটা পেকেট লাগে, ৰাতিপুৱা", None, "as"),  # Assamese letters in Bengali script
    ("আমার দশটা প্যাকেট লাগবে", None, "bn"),
    ("24 pieces", "hi-Latn", "hi-Latn"),       # no language signal: keep the current language
    ("Parachute Coconut Oil 200 ml 5 piece chahiye", None, "hi-Latn"),  # product words don't count as English
    ("I need 5 pieces of Parachute Coconut Oil 200 ml", None, "en"),
    ("ok", "en", "en"),
    ("24 pieces", None, "en"),
    ("I want 24 pieces", "hi-Latn", "en"),     # an English sentence is a switch
])
def test_detect_language(text, call_lang, expected):
    assert detect_language(text, call_language=call_lang) == expected


def test_rule_based_engine_replies_in_english_or_hinglish_only():
    assert rule_based_reply_language("hi") == "hi-Latn"
    assert rule_based_reply_language("hi-Latn") == "hi-Latn"
    assert rule_based_reply_language("ta") == "en"


# --------------------------------------------------------------------------- guards
def kinds(text: str, **ctx) -> set[str]:
    ctx.setdefault("verified", True)
    return {t["guard"] for t in run_guards(text, GuardContext(**ctx)).trips}


def test_disclosure_before_verification():
    assert kinds("Hello, I'm Marico's AI assistant. Am I speaking with Sharma Traders?", verified=False) == set()
    assert kinds("Your last order of 10 pieces is due.", verified=False) == {"DISCLOSURE"}
    assert kinds("Shall I send Parachute again?", verified=False) == {"DISCLOSURE"}
    assert kinds("Shall I send Parachute again?", verified=True) == set()


def test_store_name_containing_a_brand_is_not_a_disclosure():
    assert kinds("Am I speaking with Parachute General Stores?", verified=False,
                 store_name="Parachute General Stores") == set()


def test_discounts_only_declined():
    assert "DISCOUNT" in kinds("I can give you 10% off on this.")
    assert "DISCOUNT" in kinds("There is a scheme running this week.")
    assert kinds("I'm not able to offer any extra discount, but I can pass your request to the sales team.") == set()


def test_amounts_must_come_from_tools():
    allowed = {Decimal("168.00"), Decimal("179.50")}
    assert kinds("It is ₹168.00 per piece.", allowed_amounts=allowed) == set()
    assert kinds("It is ₹168 per piece.", allowed_amounts=allowed) == set()
    assert kinds("About Rs 180 each.", allowed_amounts=allowed) == set()   # whole-rupee rounding of 179.50
    assert kinds("It is ₹170 per piece.", allowed_amounts=allowed) == {"PRICE"}
    assert kinds("It is ₹168.40 per piece.", allowed_amounts=allowed) == {"PRICE"}  # invented paise


def test_read_back_fidelity():
    summary = {"ok": True, "total_inr": "1008.00",
               "lines": [{"quantity_units": 6, "product": "Saffola Active 1 litre"}]}
    ctx = dict(summary=summary, allowed_amounts={Decimal("1008.00"), Decimal("168.00")})
    assert kinds("6 pieces of Saffola Active 1 litre, total ₹1,008.00. Shall I place it?", **ctx) == set()
    assert kinds("६ pieces of Saffola Active 1 litre, total ₹1,008.00. Shall I place it?", **ctx) == set()
    assert kinds("Six pieces of Saffola Active, total ₹1,008.00. Shall I place it?", **ctx) == {"FIDELITY"}
    assert kinds("6 pieces of Saffola Active 1 litre. Shall I place it?", **ctx) == {"FIDELITY"}


def test_no_claims_about_the_retailers_shelf():
    assert kinds("You're running low on Parachute, so I'll add 10.") == {"SHELF_STOCK"}
    assert kinds("Your stock is low this week.") == {"SHELF_STOCK"}
    assert kinds("You usually take Parachute about every 14 days. How is your stock?") == set()


# --------------------------------------------------------------------------- identity
@pytest.mark.parametrize("text,expected", [
    ("haan ji, main hi bol raha hoon", "CONFIRMED"),
    ("yes, speaking", "CONFIRMED"),
    ("haan, Balaji Mart", "CONFIRMED"),
    ("nahi, yeh Balaji Mart nahi hai", "DENIED"),
    ("wrong number", "DENIED"),
    ("kaun?", "UNCLEAR"),
    ("", "UNCLEAR"),
])
def test_identity_lexicon(text, expected):
    assert identity_lexicon(text, "Balaji Mart") == expected


# --------------------------------------------------------------------------- confirmation in every language
@pytest.mark.parametrize("text,expected", [
    ("சரி, ஆர்டர் போடுங்க", "STRONG_AFFIRM"),        # Tamil: OK, place the order
    ("சரி", "WEAK_ACK"),                              # Tamil: OK (not a yes)
    ("ఆర్డర్ పెట్టండి", "STRONG_AFFIRM"),              # Telugu
    ("ಹೌದು, ಆರ್ಡರ್ ಮಾಡಿ", "STRONG_AFFIRM"),            # Kannada
    ("ഓർഡർ ചെയ്യൂ", "STRONG_AFFIRM"),                 # Malayalam
    ("হ্যাঁ, অর্ডার দিন", "STRONG_AFFIRM"),            # Bengali
    ("ઓર્ડર કરો", "STRONG_AFFIRM"),                   # Gujarati
    ("ହଁ, ଅର୍ଡର କରନ୍ତୁ", "STRONG_AFFIRM"),             # Odia
    ("हो, ऑर्डर करा", "STRONG_AFFIRM"),               # Marathi
    ("order podunga", "STRONG_AFFIRM"),               # romanised Tamil
    ("வேண்டாம்", "NEGATE"),
    ("ठीक है", "WEAK_ACK"),
    ("नको, एवढंच", "NEGATE"),                         # Marathi: don't want, that's all
])
def test_confirmation_lexicon_every_language(text, expected):
    from app.services.confirmation import classify_confirmation
    assert classify_confirmation(text) == expected


# --------------------------------------------------------------------------- reply script check
def test_reply_script_follows_the_language():
    from types import SimpleNamespace

    from app.conversation.providers.common import script_feedback

    def inp(initial, retailer_lang, event=None):
        return SimpleNamespace(call=SimpleNamespace(language_initial=initial), retailer_language=retailer_lang,
                               event=event)

    opening = inp("or", "or", "CALL_ANSWERED")
    assert script_feedback(opening, "नमस्कार, मी Marico तर्फे बोलत आहे.") is not None   # Marathi to an Odia shop
    assert script_feedback(opening, "ନମସ୍କାର, ମୁଁ Marico ର AI sales assistant।") is None
    assert script_feedback(inp("ta", "ta"), "Added 5 pieces, anything else?") is not None  # Tamil speaker, English reply
    assert script_feedback(inp("ta", "en"), "Added 5 pieces, anything else?") is None      # retailer switched to English
    assert script_feedback(inp("hi", "hi-Latn"), "Theek hai, 5 piece add kar diye.") is None
    assert script_feedback(inp("hi", "hi-Latn"), "ठीक है, 5 पीस जोड़ दिए।") is not None  # typed Hinglish gets Hinglish
    assert script_feedback(inp("mr", "mr"), "हो, 5 पीस जोडले.") is None
