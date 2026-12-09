"""Fixed reply texts: English ("en") and romanised Hindi ("hi-Latn"), each with an English gloss.

Used by the rule-based engine for every reply, and by the Claude engine as the safe fallback when the model fails
or a guard trips twice. Placeholders are filled only from tool results, never from free text.
"""
from __future__ import annotations

T: dict[str, dict[str, str]] = {
    "opening": {
        "en": "Hello, this is Marico's AI sales assistant calling. Am I speaking with {store}?",
        "hi-Latn": "Namaste, main Marico ki AI sales assistant bol rahi hoon. Kya meri baat {store} se ho rahi hai?",
        "gloss_hi-Latn": "Hello, I am Marico's AI sales assistant. Am I speaking with {store}?",
    },
    "opening_language_note": {
        "en": "(I can speak English or Hindi on this line.)",
        "hi-Latn": "",
        "gloss_hi-Latn": "",
    },
    "verify_again": {
        "en": "Sorry, just to check: am I speaking with someone from {store}?",
        "hi-Latn": "Maaf kijiye, bas confirm kar loon: kya aap {store} se bol rahe hain?",
        "gloss_hi-Latn": "Sorry, just to confirm: are you speaking from {store}?",
    },
    "wrong_person": {
        "en": "I'm sorry for the trouble. Thank you for your time, goodbye.",
        "hi-Latn": "Takleef ke liye maaf kijiye. Aapka samay dene ke liye dhanyavaad, namaste.",
        "gloss_hi-Latn": "Sorry for the trouble. Thank you for your time, goodbye.",
    },
    "greeting": {
        "en": "Thank you. I'm calling to help with your Marico order for this week. Do you have two minutes?",
        "hi-Latn": "Dhanyavaad. Main aapke is hafte ke Marico order mein madad ke liye call kar rahi hoon. "
                   "Kya aapke paas do minute hain?",
        "gloss_hi-Latn": "Thank you. I am calling to help with your Marico order this week. Do you have two minutes?",
    },
    "discovery": {
        "en": "You usually take {product} about every {interval} days, and your last order was {last_qty} on "
              "{last_date}. How is your stock of it?",
        "hi-Latn": "Aap aam taur par {product} har {interval} din mein lete hain, pichhli baar {last_qty} liya tha "
                   "({last_date}). Iska stock kaisa hai?",
        "gloss_hi-Latn": "You usually take {product} every {interval} days; last time you took {last_qty} "
                         "({last_date}). How is your stock of it?",
    },
    "discovery_open": {
        "en": "What would you like to order today?",
        "hi-Latn": "Aaj aap kya order karna chahenge?",
        "gloss_hi-Latn": "What would you like to order today?",
    },
    "suggest_qty": {
        "en": "Shall I add {qty} {unit} of {product}? That is about what you usually take.",
        "hi-Latn": "Kya main {product} ke {qty} {unit} add kar doon? Aap aam taur par itna hi lete hain.",
        "gloss_hi-Latn": "Shall I add {qty} {unit} of {product}? You usually take about that much.",
    },
    "ask_quantity": {
        "en": "How many {unit} of {product} would you like?",
        "hi-Latn": "{product} ke kitne {unit} chahiye?",
        "gloss_hi-Latn": "How many {unit} of {product} do you need?",
    },
    "line_added": {
        "en": "Added {qty} {unit} of {product} at {price} each. Anything else?",
        "hi-Latn": "{product} ke {qty} {unit} add kar diye, {price} per unit. Aur kuch chahiye?",
        "gloss_hi-Latn": "Added {qty} {unit} of {product}, {price} per unit. Anything else?",
    },
    "line_updated": {
        "en": "Changed {product} to {qty} {unit}.",
        "hi-Latn": "{product} ko {qty} {unit} kar diya.",
        "gloss_hi-Latn": "Changed {product} to {qty} {unit}.",
    },
    "line_removed": {
        "en": "Removed {product} from the order.",
        "hi-Latn": "{product} order se hata diya.",
        "gloss_hi-Latn": "Removed {product} from the order.",
    },
    "insufficient": {
        "en": "Your distributor has only {available} {unit} of {product} right now. Would you like {available} "
              "instead, or a different quantity?",
        "hi-Latn": "Aapke distributor ke paas abhi {product} ke sirf {available} {unit} hain. Kya {available} kar doon, "
                   "ya koi aur quantity?",
        "gloss_hi-Latn": "Your distributor has only {available} {unit} of {product} now. Shall I make it {available}, "
                         "or another quantity?",
    },
    "out_of_stock": {
        "en": "{product} is not available at your distributor right now.",
        "hi-Latn": "{product} abhi aapke distributor ke paas available nahi hai.",
        "gloss_hi-Latn": "{product} is not available at your distributor right now.",
    },
    "offer_alternative": {
        "en": "{alt} is available if you'd like it instead; no pressure.",
        "hi-Latn": "Agar chahein to {alt} available hai; koi zabardasti nahi.",
        "gloss_hi-Latn": "{alt} is available if you want it; no pressure.",
    },
    "anything_else": {
        "en": "Anything else you need?",
        "hi-Latn": "Aur kuch chahiye?",
        "gloss_hi-Latn": "Do you need anything else?",
    },
    "cross_sell": {
        "en": "One more suggestion: {product} is popular with stores like yours, and it's in stock with your "
              "distributor. Would you like to try {qty} {unit}?",
        "hi-Latn": "Ek suggestion: {product} aap jaisi dukaanon mein accha chal raha hai, aur aapke distributor ke "
                   "paas stock mein hai. Kya trial ke liye {qty} {unit} rakhenge?",
        "gloss_hi-Latn": "One suggestion: {product} sells well in shops like yours and is in stock with your "
                         "distributor. Would you keep {qty} {unit} as a trial?",
    },
    "cross_sell_declined": {
        "en": "No problem.",
        "hi-Latn": "Koi baat nahi.",
        "gloss_hi-Latn": "No problem.",
    },
    "weak_ack": {
        "en": "Just to be sure: shall I place this order? Please say yes or no.",
        "hi-Latn": "Bas confirm kar loon: kya main yeh order place kar doon? Haan ya nahi boliye.",
        "gloss_hi-Latn": "Just to confirm: shall I place this order? Please say yes or no.",
    },
    "negate_at_confirm": {
        "en": "Okay, I won't place it. Would you like to change something, or leave the order for now?",
        "hi-Latn": "Theek hai, abhi place nahi karti. Kuch badalna hai, ya order abhi rehne dein?",
        "gloss_hi-Latn": "Okay, I won't place it. Do you want to change something, or leave the order for now?",
    },
    "order_confirmed": {
        "en": "Your order is placed. Order number {order_id}, total {total}. The distributor will confirm the "
              "delivery schedule. Thank you!",
        "hi-Latn": "Aapka order place ho gaya. Order number {order_id}, total {total}. Delivery ka schedule "
                   "distributor confirm karenge. Dhanyavaad!",
        "gloss_hi-Latn": "Your order is placed. Order number {order_id}, total {total}. The distributor will confirm "
                         "the delivery schedule. Thank you!",
    },
    "stock_changed": {
        "en": "Sorry, stock changed just now: {details}. The order was not placed. Shall I revise it?",
        "hi-Latn": "Maaf kijiye, abhi stock badal gaya: {details}. Order place nahi hua. Kya main ise badal doon?",
        "gloss_hi-Latn": "Sorry, stock just changed: {details}. The order was not placed. Shall I revise it?",
    },
    "empty_order": {
        "en": "There's nothing in the order yet. What would you like to order?",
        "hi-Latn": "Order mein abhi kuch nahi hai. Kya order karna chahenge?",
        "gloss_hi-Latn": "There is nothing in the order yet. What would you like to order?",
    },
    "callback_ask_time": {
        "en": "Of course. When should we call you back?",
        "hi-Latn": "Bilkul. Hum aapko kab call karein?",
        "gloss_hi-Latn": "Of course. When should we call you back?",
    },
    "callback_confirmed": {
        "en": "Sure, we'll call you back {when}. Thank you, goodbye.",
        "hi-Latn": "Theek hai, hum aapko {when} call karenge. Dhanyavaad, namaste.",
        "gloss_hi-Latn": "Okay, we will call you {when}. Thank you, goodbye.",
    },
    "declined": {
        "en": "No problem at all, thank you for your time. Would a call at another time be better, or shall I "
              "leave it for now?",
        "hi-Latn": "Koi baat nahi, samay dene ke liye dhanyavaad. Kya kisi aur samay call karein, ya abhi rehne dein?",
        "gloss_hi-Latn": "No problem, thanks for your time. Shall we call at another time, or leave it for now?",
    },
    "goodbye": {
        "en": "Thank you for your time. Goodbye!",
        "hi-Latn": "Aapka samay dene ke liye dhanyavaad. Namaste!",
        "gloss_hi-Latn": "Thank you for your time. Goodbye!",
    },
    "dnc": {
        "en": "Understood. We won't call you again. Sorry for the disturbance, goodbye.",
        "hi-Latn": "Samajh gayi. Hum aapko dobara call nahi karenge. Pareshani ke liye maaf kijiye, namaste.",
        "gloss_hi-Latn": "Understood. We will not call you again. Sorry for the trouble, goodbye.",
    },
    "human": {
        "en": "Of course. I've asked a member of our sales team to call you back. Thank you, goodbye.",
        "hi-Latn": "Bilkul. Maine hamari sales team ko aapko call karne ke liye bol diya hai. Dhanyavaad, namaste.",
        "gloss_hi-Latn": "Of course. I have asked our sales team to call you back. Thank you, goodbye.",
    },
    "complaint": {
        "en": "I'm sorry about that. I've recorded your complaint ({category}) and the team will follow up. "
              "Would you still like to place an order today?",
        "hi-Latn": "Iske liye maaf kijiye. Maine aapki complaint ({category}) note kar li hai, team follow up karegi. "
                   "Kya aap aaj order bhi dena chahenge?",
        "gloss_hi-Latn": "Sorry about that. I have noted your complaint ({category}); the team will follow up. "
                         "Would you also like to order today?",
    },
    "complaint_details": {
        "en": "I'm sorry to hear that. Could you tell me what went wrong with the previous order?",
        "hi-Latn": "Yeh sunkar afsos hua. Pichhle order mein kya gadbad hui, bata sakte hain?",
        "gloss_hi-Latn": "Sorry to hear that. Can you tell me what went wrong with the previous order?",
    },
    "discount": {
        "en": "I'm not able to offer any extra discount, but I've passed your request to the sales team. "
              "Prices are the standard billing price.",
        "hi-Latn": "Main koi extra discount nahi de sakti, lekin aapki request sales team ko bhej di hai. "
                   "Price standard billing price hi rahega.",
        "gloss_hi-Latn": "I cannot give any extra discount, but I have sent your request to the sales team. "
                         "The price stays at the standard billing price.",
    },
    "stock_enough": {
        "en": "Understood, thanks for letting me know. Is there anything else you need this week?",
        "hi-Latn": "Samajh gayi, batane ke liye dhanyavaad. Is hafte aur kuch chahiye?",
        "gloss_hi-Latn": "Understood, thanks for telling me. Do you need anything else this week?",
    },
    "insight_noted": {
        "en": "I've noted the competitor offer for our team.",
        "hi-Latn": "Competitor ke offer ki baat maine team ke liye note kar li hai.",
        "gloss_hi-Latn": "I have noted the competitor's offer for the team.",
    },
    "unclear": {
        "en": "Sorry, I didn't catch that clearly. Could you please repeat?",
        "hi-Latn": "Maaf kijiye, saaf sunai nahi diya. Kya aap dobara bol sakte hain?",
        "gloss_hi-Latn": "Sorry, I did not hear clearly. Could you say it again?",
    },
    "unclear_quantity": {
        "en": "Sorry, I didn't catch the product and quantity clearly. Could you repeat them?",
        "hi-Latn": "Maaf kijiye, product aur quantity saaf sunai nahi di. Kya dobara bata sakte hain?",
        "gloss_hi-Latn": "Sorry, I did not hear the product and quantity clearly. Could you repeat them?",
    },
    "unclear_offer_callback": {
        "en": "Sorry, the line isn't clear. Shall we call you back at a better time?",
        "hi-Latn": "Maaf kijiye, awaaz saaf nahi aa rahi. Kya hum aapko kisi aur samay call karein?",
        "gloss_hi-Latn": "Sorry, the line is not clear. Shall we call you at another time?",
    },
    "language_unsupported": {
        "en": "I'm sorry, on this line I can only speak English or Hindi. Shall I ask a colleague who speaks "
              "{language} to call you back?",
        "hi-Latn": "Maaf kijiye, is line par main sirf English ya Hindi bol sakti hoon. Kya {language} bolne wale "
                   "sahyogi aapko call karein?",
        "gloss_hi-Latn": "Sorry, on this line I can only speak English or Hindi. Shall a colleague who speaks "
                         "{language} call you back?",
    },
    "price": {
        "en": "{product} is {price} per {unit} at billing price.",
        "hi-Latn": "{product} ka billing price {price} per {unit} hai.",
        "gloss_hi-Latn": "{product}'s billing price is {price} per {unit}.",
    },
    "not_found": {
        "en": "Sorry, I couldn't find that product. We have Parachute, Saffola, Livon, Set Wet and Nihar products. "
              "Which one do you mean?",
        "hi-Latn": "Maaf kijiye, yeh product nahi mila. Hamare paas Parachute, Saffola, Livon, Set Wet aur Nihar ke "
                   "products hain. Aap kaunsa chahte hain?",
        "gloss_hi-Latn": "Sorry, I did not find that product. We have Parachute, Saffola, Livon, Set Wet and Nihar. "
                         "Which one do you want?",
    },
    "delivery": {
        "en": "The distributor will confirm the delivery schedule.",
        "hi-Latn": "Delivery ka schedule distributor confirm karenge.",
        "gloss_hi-Latn": "The distributor will confirm the delivery schedule.",
    },
    "technical_retry": {
        "en": "Sorry, one moment, could you repeat that?",
        "hi-Latn": "Maaf kijiye, ek pal, kya aap dobara bol sakte hain?",
        "gloss_hi-Latn": "Sorry, one moment, could you repeat that?",
    },
    "technical_failure": {
        "en": "Sorry, we're having a technical problem. We'll call you back shortly. Goodbye.",
        "hi-Latn": "Maaf kijiye, technical dikkat aa rahi hai. Hum aapko thodi der mein call karenge. Namaste.",
        "gloss_hi-Latn": "Sorry, there is a technical problem. We will call you back shortly. Goodbye.",
    },
    "dnc_active": {
        "en": "Sorry to disturb you. Goodbye.",
        "hi-Latn": "Pareshani ke liye maaf kijiye. Namaste.",
        "gloss_hi-Latn": "Sorry for the disturbance. Goodbye.",
    },
    "line_added_short": {
        "en": "Added {qty} {unit} of {product} at {price} each.",
        "hi-Latn": "{product} ke {qty} {unit} add kar diye, {price} per unit.",
        "gloss_hi-Latn": "Added {qty} {unit} of {product}, {price} per unit.",
    },
    "discovery_next": {
        "en": "You also usually take {product} about every {interval} days. How is your stock of that?",
        "hi-Latn": "Aap {product} bhi aam taur par har {interval} din mein lete hain. Uska stock kaisa hai?",
        "gloss_hi-Latn": "You also usually take {product} every {interval} days. How is its stock?",
    },
    "product_choice": {
        "en": "Which one do you mean: {options}?",
        "hi-Latn": "Aapko kaunsa chahiye: {options}?",
        "gloss_hi-Latn": "Which one do you want: {options}?",
    },
    "product_confirm": {
        "en": "Do you mean {product}?",
        "hi-Latn": "Kya aapka matlab {product} hai?",
        "gloss_hi-Latn": "Do you mean {product}?",
    },
    "usual_choice": {
        "en": "Is it the {product} you usually take, or {others}?",
        "hi-Latn": "Kya woh {product} jo aap aam taur par lete hain, ya {others}?",
        "gloss_hi-Latn": "Is it the {product} you usually take, or {others}?",
    },
    "qty_confirm": {
        "en": "That's {units} {unit} of {product} ({expression}), right?",
        "hi-Latn": "Matlab {product} ke {units} {unit} ({expression}), sahi?",
        "gloss_hi-Latn": "That means {units} {unit} of {product} ({expression}), right?",
    },
    "qty_case": {
        "en": "How many {unit} would that be? I can only take the order in {unit}.",
        "hi-Latn": "Usmein kitne {unit} honge? Main order {unit} mein hi le sakti hoon.",
        "gloss_hi-Latn": "How many {unit} would that be? I can take the order only in {unit}.",
    },
    "qty_exact": {
        "en": "Could you tell me the exact number of {unit} you'd like?",
        "hi-Latn": "Exact kitne {unit} chahiye, bata dijiye?",
        "gloss_hi-Latn": "Please tell me exactly how many {unit} you need.",
    },
    "qty_range": {
        "en": "Should I put {low} or {high}? Please tell me one number.",
        "hi-Latn": "{low} ya {high}? Ek number bata dijiye.",
        "gloss_hi-Latn": "{low} or {high}? Please tell me one number.",
    },
    "summary_hi": {
        "en": "{text}",
        "hi-Latn": "Aapka order: {lines}. Total {total}, billing price par.{stale} Delivery ka schedule distributor "
                   "confirm karenge. Kya main yeh order place kar doon?",
        "gloss_hi-Latn": "{canonical}",
    },
    "which_line": {
        "en": "Which product should I change: {options}?",
        "hi-Latn": "Kaunsa product badalna hai: {options}?",
        "gloss_hi-Latn": "Which product should I change: {options}?",
    },
    "complaint_order_no": {
        "en": "Understood. The team will follow up on your complaint. Thank you, goodbye.",
        "hi-Latn": "Theek hai. Team aapki complaint par follow up karegi. Dhanyavaad, namaste.",
        "gloss_hi-Latn": "Okay. The team will follow up on your complaint. Thank you, goodbye.",
    },
}


def render(key: str, lang: str, **kw) -> tuple[str, str]:
    """(text, english_gloss) for a template in `lang` ("en" or "hi-Latn"; anything else falls back to English)."""
    entry = T[key]
    lang = lang if lang in entry else "en"
    text = entry[lang].format(**kw)
    gloss = text if lang == "en" else entry.get(f"gloss_{lang}", entry["en"]).format(**kw)
    return text, gloss
