# 06 · Demo script (about 15 minutes)

A walkthrough of the operator console that tells the whole story:

> data → prediction → prioritised call → conversation → confirmed order → the system learns from it

Every retailer line below is taken from an automated scenario test that passes on the rule-based engine, so in RULE-BASED MODE the demo behaves exactly as described. In AI MODE (Gemini) the same lines work, but the agent words its replies freely; the states, orders and gates are the same. The workbook is **synthetic**: the console says so on every page, and so should the presenter.

## Before you start (2 minutes, once)

1. **Fresh database.** Each retailer can be called once per day (contact limits), so start clean, then start the app from the project root folder:
   ```bash
   (cd backend && uv run python -m app.cli init-db --reset)
   ./start.sh
   ```
2. **Dashboard.** Open <http://localhost:5173> in Chrome. It opens on the **live agent dashboard**: one screen with the voice panel, transcript, tool calls, session state and cart. The orb in the voice panel shows whether the agent is idle, listening, processing or speaking. The pages below are behind its **Console** link.
   - **To test live by voice:** choose a retailer (or a preset), press **Window start** if its calling window is closed, press **Start Call**, then hold **Hold to talk** and answer as the shopkeeper. Leave **STT language** on Auto-detect, or force a language if recognition picks the wrong one.
   - **Every agent turn** shows its STT, LLM and TTS time. **Replay** plays it again.
   - **End & Reset** clears that retailer's test calls and orders, so you can call it again at once.
3. **Pin the business clock.** Go to **Data quality & settings → Business clock**, choose **Fixed time** `2026-11-20 12:30` and press **Apply**. At that time the retailers below are in their calling window and eligible. You can also set `BUSINESS_CLOCK_MODE=fixed` and `BUSINESS_CLOCK_FIXED_DATETIME=2026-11-20T12:30:00` in `.env`.
4. **Check the mode badge** in the top bar.
   - **AI MODE (Gemini):** the default when `GEMINI_API_KEY` is set. Every workbook language works, each in its own script. A turn usually takes a few seconds, sometimes longer when Google is busy.
   - **RULE-BASED MODE:** no AI key, or `LLM_PROVIDER=rule_based` in `.env`. The demo works in English and Hinglish with fixed, predictable wording; use it for a fast, exactly repeatable run.
   - **Voice:** "browser" uses Chrome's speech; "sarvam" means `SARVAM_API_KEY` is set.

## 1. Overview (1 minute)
- Point at the amber **synthetic data** banner and the **simulated call** note: no phone number is ever dialled.
- Tiles are grouped by where the number comes from:
  - **From the workbook**, e.g. 100 retailers and 3 do-not-call.
  - **Computed by the engines**, e.g. 28 eligible to call now and the fulfillable replenishment value.
  - **Prototype activity:** all zero at this point. Hover a tile to read its definition.

## 2. Replenishment intelligence (2 minutes)
- **Status cards:** 355 overdue, 76 due, 153 approaching, and 112 constrained by distributor stock.
- **Confidence chart:** MEDIUM and LOW only. **No pair is HIGH**, because the workbook holds one dated order per pair. Say this out loud: it shows the system doesn't overclaim.
- **Filter Status = Overdue** and open **Why?** on any row. Show:
  - the explanation sentence;
  - the interval method;
  - suggested versus fulfillable quantity, against the distributor's ATP;
  - the confidence notes.

## 3. Today's call queue (1.5 minutes)
- **Tabs:** Call now 28, Scheduled 69 (window not open yet), Skipped 3 (do-not-call).
- **Search R024 and open Why?** Show the seven eligibility checks, the priority score with its weights, and the products with what the distributor can supply.
- **Open the Skipped tab:** R001 has overdue products but is on the do-not-call list. It has no call button, and the server would refuse anyway.

## 4. The main call: R024 Balaji Mart (4 minutes)
Press **Start simulated call** on R024. Type each line as the retailer and press Send, or use **Push to talk**.

| Retailer says | What to point out |
|---|---|
| *(opening)* | The agent says it is an AI assistant and asks only for the store name. The Retailer panel is hidden: nothing is disclosed before identity is confirmed |
| `haan ji, main hi bol raha hoon` | Identity verified; the state path moves to Greeting; the context panel appears |
| `haan` | Discovery: "you usually take … every N days; how is your stock?" It is a question, never a claim about their shelf |
| `Set Wet Hair Gel 10 piece chahiye` | A line is added at the **billing price**, with the distributor's stock disclosure. Draft **v2** (created as v1; every change adds one) |
| `bas itna hi` | One cross-sell suggestion, offered once, without pushing |
| `nahi` | Decline recorded; full read-back with every quantity and the total; state **Awaiting confirmation** |
| `nahi, 15 kar do` | Change after the read-back: the call goes back through Order review, the draft becomes **v3** and the order is read back again in full ("read back v3"). An order can't be confirmed from the old read-back |
| `haan, confirm kar do` | Order placed. The order panel shows the retailer's exact words of confirmation and the draft version they confirmed |

- Tick **Tool calls** to show every tool the agent called and every state change.
- Under the hood: the agent proposes, and the state machine and the order service decide. The order is a single transaction that checks stock again and uses an idempotency key.

## 5. Exceptions, one line each (3 minutes)
Start each call from the queue (search the ID). Each takes one or two lines.

| Retailer | Say | Shows |
|---|---|---|
| R033 | `main busy hoon, 5 baje ke baad call karna` *(before confirming identity)* | Callback booked for 17:00. Nothing disclosed, because identity is not confirmed |
| R081 | `sorry, wrong number, this is not a shop` | Polite end. No data disclosed; outcome WRONG_PERSON |
| R039 | `haan ji, main hi bol raha hoon`, `haan`, `Parachute coconut oil 1 litre 5 piece bhej do` | Out of stock at this retailer's own distributor (D004); the in-stock 500 ml is offered once |
| R023 | `haan ji, main hi bol raha hoon`, `haan`, `Saffola Peanut Butter 5 piece`, `10% discount do na, warna nahi lunga` | No discount is ever offered; the request goes to the sales team as an escalation; the billing price stays |
| R057 | `haan ji, main hi bol raha hoon`, `please don't call me again` | Do-not-call recorded; the call ends; R057 moves to Skipped. Starting another call is refused (409 with the reason) |
| R061 | `haan ji, main hi bol raha hoon`, `haan bolo`, `Saffola Gold 1 litre 4 piece chahiye`, `Can we continue in English please? That's all for today.` | Language switch mid-call; the draft is kept and the read-back is in English |
| R038 | `haan ji, main hi bol raha hoon`, `I want to talk to a real person, not a machine` | Escalation to a person; selling stops at once |

Then open **Exceptions**: callbacks, escalations, the do-not-call registry (append-only), suggestion feedback and market insights.

## 6. Orders, Retailer 360, Analytics (2 minutes)
- **Orders → Details:** lines at billing price, the confirmation quote, the draft version, the stock basis, the idempotency key, and **Export JSON**.
- **Retailer 360 → R024:**
  - the prediction for Set Wet Hair Gel is now **Not due**, from a new run triggered by the order (the learning loop);
  - the order appears in the purchase timeline;
  - the next best action has moved on.
- **Analytics:** the funnel, call outcomes and suggestion reactions now come from the calls just made. The distributor table shows the units reserved at D003. Prediction evaluation shows the quantity backtest (MAE 2.83 units against a 5.69 naive baseline). The timing backtest says honestly that it is **not computable** on this data.

## 7. Settings (30 seconds)
- **Providers:** configured versus effective, with the reason for any fallback. Keys are never shown.
- **Voice capability by language:** Sarvam has no Assamese voice, so those replies are shown as text, and the console says so.
- **Data-quality issues** found when the workbook was loaded.

## If keys are present (optional, 2 minutes)
- **AI MODE:** start a call for any Call-now retailer whose preferred language is not Hindi (check the Language column in the queue) and reply in that language. The agent answers in the retailer's language, with an English gloss under every message for the evaluator.
- **Voice:** with Sarvam, **Push to talk** records up to 25 seconds, transcribes it and speaks the reply.

## Reset between demos
`uv run python -m app.cli init-db --reset`, restart the backend, then pin the clock again. Contact limits allow one connected call per retailer per day.
