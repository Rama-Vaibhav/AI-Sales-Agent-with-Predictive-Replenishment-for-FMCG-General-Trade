# 07 · Business impact assessment

The workbook is **synthetic challenge data**, so nothing here is a statement about real sales. Results are kept in four separate buckets so that a measurement, a model output and a hypothesis are never mixed. No revenue uplift and no prediction accuracy are claimed without evidence.

## Bucket 1 · Measured from prototype activity

These figures are read from stored records: the **Overview** and **Analytics** pages and `/api/analytics/*`.

| Measured | Source |
|---|---|
| Calls by stage: started, answered, verified, lines captured, read back, confirmed | `call_sessions`, state transitions, drafts, orders |
| Conversion: verified calls that ended in a confirmed order | same |
| Order value and average order value, at billing price | `orders` |
| Reactions to suggestions (accepted, declined, deferred) and where order lines came from | `recommendation_feedback`, draft lines |
| Callbacks, complaints, escalations, do-not-call requests, market insights | exception tables |

**What these numbers are not:**
- They come only from simulated calls made in this prototype, by a demo presenter or a test script, so they are **not evidence of business performance**.
- They start at zero on a fresh database.
- Their value is to show that every business metric can be produced from first-party records with no hand-entered figure. A pilot would fill the same tables with real calls.

## Bucket 2 · System outputs on the workbook

These are computed by the engines from the workbook at business time 20 Nov 2026 12:30 (the snapshot date).

| Output | Value |
|---|---|
| Retailer × SKU pairs scored | 1,000 |
| Overdue / due / approaching | 355 / 76 / 153 |
| Needed but constrained by the mapped distributor's stock | 112 pairs (52 of them out of stock there) |
| Value of suggested quantities, at billing price | ₹11,81,672 |
| Of which the mapped distributor can supply now | **₹10,01,552** |
| Blocked by distributor stock | ₹1,80,120 |
| Confidence mix | MEDIUM 702 · LOW 298 · HIGH 0 |
| Lapsed pairs (far past due; may have switched brand or stopped stocking) | 31 |
| Call queue at 12:30 | 28 call now · 69 scheduled (window not open) · 3 skipped (do-not-call) |
| Quantity rule, one-step backtest (MAE / MAPE) | 2.83 units / 34%, against 5.69 / 135% for a naive baseline |
| Reorder-timing accuracy | **Not measurable**: one dated order per pair |

**How to read these numbers:**
- **₹10.0 lakh** is the addressable value at billing price if every suggestion the stock can support were ordered now. It is an upper bound for this snapshot, **not** a revenue forecast or an uplift. Most replenishment would happen anyway; only the incremental part counts as impact (earlier capture, avoided stock-outs, cross-sell).
- **The ₹1.8 lakh blocked by stock** is a supply-chain signal: the queue keeps these retailers out of "Call now" when stock is the only thing a call could sell.
- **No pair reaching HIGH confidence** is deliberate. With one dated order per pair, evidence for timing is thin, and the system says so instead of inventing certainty.

## Bucket 3 · Production scenarios (hypothetical)

These scenarios illustrate scale and economics. Every input is an assumption from Bucket 4, and none is a result.

### Capacity
- One human telecaller completes about 80–120 calls a day (B01).
- At the 5 lakh attempts a day used in the scaling roadmap, that is **4,167–6,250 telecaller-days every day**.
- The AI system's limit is channels and budget, not headcount. To compare cost, multiply your loaded cost per telecaller-day by those numbers, then set the result against the AI cost per connected call below.

### Cost per connected call and per order
From `08_scaling_and_cost.md`. A connected call lasts 2–4 minutes, and the LLM range runs from a typical call to a long one.

| Conversation model | Per connected call | Per order at 15% / 25% / 35% conversion |
|---|---|---|
| **Gemini 3.5 Flash-Lite (the prototype's engine; tokens measured live)** | **₹9–20** | **₹57–133 / ₹34–80 / ₹25–57** |
| Claude Opus 5.5 (alternative engine; tokens estimated) | ₹18–51 | ₹123–337 / ₹74–202 / ₹53–145 |
| Claude Sonnet 5.5 | ₹12–32 | ₹80–215 / ₹48–129 / ₹34–92 |
| Claude Haiku 5.5 | ₹6–16 | ₹43–109 / ₹26–66 / ₹19–47 |

Speech (Sarvam) and telephony make up ₹5.6–14 of each figure. The rest is the AI engine. With Gemini Flash-Lite the engine costs about ₹3 per call, so speech and telephony become the larger part. Choosing a model per call type is the main cost lever. Any switch must first pass the 19-scenario suite run as an evaluation; it is not a free saving.

### Value capture
- If calls converted a share of the snapshot's fulfillable value (₹10.0 lakh over 100 retailers): 10% would mean ₹1.0 lakh of orders, 25% ₹2.5 lakh, and 40% ₹4.0 lakh, per refresh cycle.
- These are **order values, not uplift**. Uplift can only be shown against a control group (see below).

## Bucket 4 · Assumptions

| ID | Assumption | Used for |
|---|---|---|
| B01 | A human telecaller completes about 80–120 calls a day | Capacity comparison |
| B02 | A connected AI call lasts 2–4 minutes; about 60% of attempts connect | Cost and concurrency |
| B03 | Calling happens inside the retailers' windows, 10:00–19:00 IST. The workbook mix is 40% at 17:00–19:00, 29% at 12:00–14:00, 19% at 15:00–17:00 and 12% at 10:00–12:00 | Peak load |
| B04 | Prices come from public price lists or published third-party reports, with sources in doc 08 | Cost model |
| B05 | The uplift from prioritisation and recommendations is **not measured** in this prototype | Scenarios only |
| B06 | ₹88 per US dollar | Converting LLM prices |
| B08 | Gemini tokens per call are **measured** on one live order call (7 agent turns, 14 model requests: 126K input tokens, of which 29K cached, and 1.5K output including thinking). A long call is assumed to cost twice as much | Gemini cost |
| B07 | The Claude tokens per call are an estimate: 12–20 model rounds, about 6–9K cached and about 1K new input tokens per round, and 300–700 output tokens per round at effort `low`. They are **not measured**, because no API key was available | LLM cost |

## How impact would be measured in a pilot

1. **Randomise by retailer** within each distributor. The treatment group gets AI calls driven by the next best action; the control group gets business as usual. Run for 4–8 weeks.
2. **Primary metrics:**
   - order frequency and value per retailer;
   - share of overdue pairs replenished within N days;
   - out-of-stock incidents reported by retailers;
   - cross-sell adoption.
3. **Guardrails:**
   - do-not-call and complaint rates;
   - escalations;
   - orders cancelled after confirmation;
   - read-back corrections per order, a proxy for capture errors.
4. **Cost:** cost per connected call and per incremental order, from provider invoices.
5. **Prediction quality:** once the order history holds three or more dated orders per pair, re-run the timing backtest (`uv run python -m app.cli evaluate`). The harness already exists and currently reports "not computable" rather than a number.
