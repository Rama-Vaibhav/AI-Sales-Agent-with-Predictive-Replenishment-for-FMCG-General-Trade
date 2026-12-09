# 03 · Predictive Replenishment and Next Best Action: Methodology

Guiding rule: **every number is computed from stored records, every output carries its own explanation, and nothing is presented as more certain than the evidence allows.**

Predictions are *hypotheses about when a retailer may need a product*. They are not demand guarantees and say nothing about the retailer's actual shelf stock.

---

## 3.1 What the data can and cannot support

From doc 01:

- Each retailer × SKU pair has **one dated purchase** (`Order_Date`, `Last_Order_Quantity_Units`), **one undated earlier quantity** (`Previous_Order_Quantity_Units`) and an **average monthly quantity**.
- There is no sequence of order dates, so the workbook **cannot yield an observed per-SKU reorder interval**, and reorder timing **cannot be backtested** on it.
- Retailer-level `Purchase_Frequency_Days` measures how often the retailer orders *anything*. It is not a per-SKU cadence: 72% of pairs are already older than it.

The method therefore:

1. Derives a per-SKU interval from **consumption**: how long the last order lasts at the average monthly rate.
2. Moves gradually toward **observed** intervals as real confirmed orders arrive (the learning loop).
3. Caps confidence where the evidence is thin.

## 3.2 Reorder interval and expected reorder date

For each retailer × SKU pair, with business date `D`:

| Step | Formula / rule |
|---|---|
| Sell-through rate | `r = Average_Monthly_Quantity_Units / 30` units per day |
| Prior (consumption-implied cover) | `I_prior = Last_Order_Qty / r`, clamped to `[7, 60]` days (configurable, half-up rounding) |
| Observed intervals | Gaps between consecutive **dated** `purchase_events` for the pair. The workbook gives n = 0; each confirmed prototype order adds one |
| Interval estimate | `I = (n · median(observed) + k · I_prior) / (n + k)` with prior weight `k = 2` (configurable). With n = 0 this equals `I_prior`. As observations accumulate, they dominate |
| Expected reorder date | `Expected = Last_Order_Date + round(I)` |
| Days until due | `d = Expected − D` (negative means late) |

**Estimator order and method label (stored on every prediction):**

1. `OBSERVED_BLENDED`: n ≥ 1 observed per-SKU interval, blended with the prior as above.
2. `CONSUMPTION_IMPLIED`: per-SKU cover from the last-order quantity and the monthly rate. This is what every workbook-only pair uses.
3. `RETAILER_FREQUENCY`: `Purchase_Frequency_Days`, used **only** when per-SKU quantity data is missing or invalid (e.g. a monthly rate of 0). Always LOW confidence.
4. `INSUFFICIENT_DATA`: no dated purchase or no usable rate.

> **Deviation from the brief, stated openly.** The brief ranks retailer-level frequency second and a "documented estimate" third. The data shows retailer frequency is an order-occasion cadence, not a per-SKU interval (doc 01 F3). Using it would mark 72% of pairs overdue on day one. The consumption-implied cover is per-SKU, derived from observed quantities, and plausible on every row (10–39 days). So it ranks above retailer frequency. Retailer frequency still drives *when to call* (§3.7) and is the last-resort fallback.

## 3.3 Suggested reorder quantity

| Step | Rule |
|---|---|
| Typical order size | `Q_typ` = median of the last ≤ 3 order quantities (workbook: `Previous` and `Last`, so their mean; confirmed prototype orders join the list) |
| Bounds | The suggestion must lie within `[min, max]` of those observed quantities. No extrapolation beyond what the retailer has actually ordered |
| Plausibility flag | If `Q_typ > 2 × Average_Monthly_Qty`, flag it and lower confidence (never happens in the workbook) |
| MOQ | Round up to a multiple of `MOQ_Units` |
| Stock cap | `fulfillable = min(Q, ATP)`. If `ATP < Q`, the status becomes INVENTORY_CONSTRAINED and both numbers are kept |

**Why order size rather than "daily rate × horizon"?** Retailers decide per order occasion, and the two observed order sizes are the most direct evidence. The consumption rate already sets the *timing*, and reusing it to multiply out a quantity would be circular. `r × I` is still shown in the explanation as the expected sell-through for context.

**In conversation the suggestion is only a starting point.** The agent first asks about current stock and need, anchors on the last order ("last time you took 12 pieces"), and never assumes the shelf is empty.

## 3.4 Replenishment status (thresholds in `config/intelligence.yaml`)

| `timing_status` | Rule (default) |
|---|---|
| INSUFFICIENT_DATA | Method = INSUFFICIENT_DATA |
| NOT_DUE | `d > 7` |
| APPROACHING_REORDER | `1 ≤ d ≤ 7` |
| DUE_FOR_REORDER | `−3 ≤ d ≤ 0` |
| OVERDUE | `d < −3`. Also marked **lapsed** if days since the last order exceed 2.5 × I. A lapsed pair is not dropped, but its confidence falls and its explanation says the retailer may have delisted or switched |

`replenishment_status` = `timing_status`, except it becomes **INVENTORY_CONSTRAINED** when the pair is APPROACHING / DUE / OVERDUE and the mapped distributor's `ATP < suggested quantity`. Both fields are stored, so no information is lost.

**Workbook result at business date 2026-11-20** (computed during analysis; Phase 3 code recomputes it):

| Status | Pairs |
|---|---:|
| OVERDUE | 355 |
| NOT_DUE | 304 |
| APPROACHING_REORDER | 153 |
| INVENTORY_CONSTRAINED | 112 (52 of them out of stock) |
| DUE_FOR_REORDER | 76 |

## 3.5 Confidence (evidence score, not a probability)

Confidence is a **points score from 0 to 100, mapped to a tier**. It ranks evidence quality and **is not a calibrated probability**, so no percentage is ever shown as a likelihood.

| Factor | Points |
|---|---|
| **Interval evidence** | n ≥ 3 observed intervals with CV ≤ 0.35 → 40 · n ≥ 2 → 30 · n = 1 → 25 · consumption-implied → 20 · retailer-frequency fallback → 5 |
| **Order-size consistency** `\|Last − Prev\| / mean` | ≤ 0.2 → 25 · ≤ 0.5 → 15 · else 5 |
| **Recency** (days since ÷ I, using the published whole-day interval) | ≤ 1.5 → 20 · ≤ 2.5 → 10 · else (lapsed) 0 |
| **Completeness** (date, both quantities, rate all valid) | 15, or 5 if partial |

| Tier | Rule |
|---|---|
| **HIGH** | Score ≥ 80 **and** n ≥ 2 observed per-SKU intervals **and** those intervals are regular (CV ≤ 0.35) |
| **MEDIUM** | Score ≥ 65, or ≥ 80 without observed intervals |
| **LOW** | Score < 65 |

The HIGH cap is deliberate. From the workbook alone, the result is **702 MEDIUM / 298 LOW / 0 HIGH**, which is the honest reading of one dated order per pair. HIGH appears only once repeat purchases are observed.

## 3.6 Evaluating the predictions

| Evaluation | Method | Status on the workbook |
|---|---|---|
| **Timing backtest** (rolling origin, no look-ahead) | For each pair with ≥ 3 dated events, predict event *k* using only events before *k*, then measure absolute error in days. Report MAE, the median, the share within ±3 days, and the number of eligible pairs | **0 eligible pairs.** The workbook has one dated event per pair. This is reported as such and is never claimed as accuracy. The harness is unit-tested on synthetic fixtures (clearly labelled as fixtures) |
| **Quantity backtest** (one step) | Predict `Last` using only the earlier `Previous` → MAE and MAPE against a naive global-mean baseline | Measured during profiling (n = 1,000): previous-quantity predictor **MAE 2.83 units (MAPE 34.3%)** against a global-mean baseline (mean of previous quantities, no look-ahead) of **MAE 5.69**. `Average_Monthly` as predictor gives MAE 2.32 but **may leak** the last order (DQ08) and is reported with that caveat |
| **Outcome check** | When a prototype order confirms, compare it with the prediction current at that moment: date error and quantity error | Accrues during the demo. **Caveat:** an order triggered by our own call is not an organic reorder, so these are labelled *prototype outcome checks* and kept separate from accuracy |
| **Consistency diagnostics** | Distribution of days-since against the interval. Retailer frequency against per-SKU cover | Reported for transparency (e.g. "72% of pairs exceed retailer frequency") |

**Conclusion carried into the deliverables:** the data does not justify training a predictive model. The explainable rule-based baseline is kept, and the evaluation harness is ready for real transaction history.

## 3.7 Next Best Action engine

### Inputs
Current predictions, retailer preferences (window, segment, typical order value), effective DNC, open callbacks, complaints and escalations, call history (outcomes, attempts, declines), ATP and freshness, the business clock, and the config.

### Output fields
- `action` ∈ {CALL_NOW, SCHEDULE_CALL, SCHEDULE_CALLBACK, RESOLVE_COMPLAINT, HUMAN_ESCALATION, SKIP_CALL, NO_ACTION}
- `objectives` ⊆ {RECOMMEND_REPLENISHMENT, SUGGEST_CROSS_SELL, EXPLORE_ASSORTMENT_GAP}

The brief lists all ten values as one set. They are split here because *whether and when to contact* is a different decision from *what the call is for*, and a single call can carry several objectives.

### Step 1: hard gates
Gates are deterministic code and run before any scoring. Every gate is evaluated and stored in `eligibility` for audit. The first gate that fails decides the action.

| # | Gate | Result |
|---|---|---|
| G1 | Effective DNC | **SKIP_CALL**, which overrides every opportunity |
| G2 | Open complaint | **RESOLVE_COMPLAINT**: a service follow-up, sales suppressed while it is open (configurable) |
| G3 | Pending human escalation | **HUMAN_ESCALATION**: routed to a human sales representative. The AI does not call |
| G4 | Pending callback | If due now (within a 60-minute grace): **CALL_NOW** with a callback objective. If in the future: **SCHEDULE_CALLBACK** at the requested time. The retailer's explicit request outranks the preferred window |
| G5 | Contact limits | Connected call in the last 24 h → wait out the cooldown. Retailer declined in the last 3 days → defer. ≥ 3 unsuccessful attempts in a rolling 7 days → **NO_ACTION** (attempt limit). Last attempt under 4 h ago → **SCHEDULE_CALL** after the gap |
| G6 | Real opportunity | Opportunities = DUE / OVERDUE pairs, plus APPROACHING pairs within 2 days of due, with **fulfillable quantity ≥ MOQ**. If only constrained pairs remain: **NO_ACTION**, listed under *inventory-constrained*. If only later APPROACHING pairs remain: **SCHEDULE_CALL** at expected date − 2 days. If none: **NO_ACTION** with the next review date |
| G7 | Calling window (after scoring) | Window open now → CALL_NOW. Later today → SCHEDULE_CALL at window start. Window passed → next day's window |

### Step 2: priority score
The score applies only to retailers that pass the gates. All weights are configurable, and each has a stated rationale:

| Factor | Weight | Definition | Rationale |
|---|---:|---|---|
| Urgency | 0.30 | Highest over opportunities: OVERDUE 1.0 (lapsed 0.6) · DUE 0.85 · APPROACHING 0.5 | Late replenishment risks a lost sale |
| Opportunity value | 0.25 | Percentile rank of Σ fulfillable qty × billing price across scored retailers | Call capacity is finite, so value per call matters |
| Confidence | 0.20 | Value-weighted mean: HIGH 1.0 · MEDIUM 0.65 · LOW 0.3 | Low-evidence opportunities must not outrank strong ones |
| Fulfillability | 0.15 | Fulfillable value ÷ total opportunity value, × 0.5 if stock is stale | A call that can't be fulfilled wastes everyone's time |
| Segment | 0.10 | High 1.0 · Medium 0.7 · Rural / Semi-urban 0.5 · Low 0.4 | Relationship value. Rural ranks above Low as a coverage-expansion priority (a business assumption, editable) |
| Attempt penalty | −5 each | Per unsuccessful attempt in 7 days | Avoids hammering unreachable retailers |

Tiers: **P1 ≥ 70**, **P2 50–69**, **P3 35–49**. A score **< 35 → NO_ACTION** ("opportunity too weak today"), with a next review date.

### Step 3: objectives
- RECOMMEND_REPLENISHMENT whenever opportunities exist.
- At most **one** of SUGGEST_CROSS_SELL or EXPLORE_ASSORTMENT_GAP, and only when the candidate is validated (§3.8), in stock and not declined in the last 30 days.

### Explanations
Explanations are built from the computed factors with templates; the LLM is not used. The facts in the two examples below are real computed values. The priority tier is only illustrative until the Phase 4 engine computes it.

> **CALL_NOW · P‑tier (computed in Phase 4)** · R068 Sharma Kirana Store, Pune. Saffola Gold 5 L was last ordered on 8 Oct (9 units). At ~0.27 units/day that covers ~34 days, so it was expected around 11 Nov and is 9 days overdue (MEDIUM confidence: consistent order sizes of 9 and 10, but timing is consumption-based with no repeat-order history). Saffola Gold 1 L and Parachute Aloe Vera 200 ml are also overdue. Distributor D007 can fulfil all three (ATP 70 / 19 / 91). The calling window 12:00–14:00 is open. Ask about current stock before suggesting ~10 units.

> **SKIP_CALL** · R001 Sharma Traders. Do-Not-Call is set (source: workbook). This overrides 6 overdue and 1 due replenishment opportunities.

### Lifecycle
An NBA expires at the end of its contact window or the business day. A new run supersedes it. When a call starts from it, it becomes CONSUMED. Every row is kept.

## 3.8 Cross-sell and assortment rules (the labels are hints, validated first)

| Label | Validation against history and stock | Candidate |
|---|---|---|
| Saffola Gold replenishment | Buys P006/P007 → covered by replenishment. Otherwise → cross-sell | P006 (1 L) as the entry pack |
| Parachute 200→500 ml trade-up | Only if the retailer buys P002 and not P001 | P001 |
| Saffola Oats cross-sell | Suggest only an oats SKU **not** in their history (P009 / P010 / P011) | That SKU, or nothing |
| Livon / Set Wet personal care cross-sell | Suggest a Livon or Set Wet SKU not in their history, preferring brands in `Preferred_Brands` | That SKU, or nothing |
| No clear opportunity | Nothing | — |
| *(any label)* Preferred brand with no purchase rows | EXPLORE_ASSORTMENT_GAP, phrased as a question ("Do you keep Nihar? Our 200 ml is available"), never as "you don't stock it" | In-stock SKU of that brand |

When several candidates qualify, they are ranked by:

1. Brand appears in `Preferred_Brands`.
2. Stock status Available above Low.
3. Peer adoption: the share of same-segment retailers who buy the SKU.

Cross-sell quantity = the **median last-order quantity of that SKU among same-segment retailers** (half-up rounding), capped by ATP and labelled *"peer-based trial quantity"*. Every candidate is written to `assortment_opportunities` with its rationale and the label it came from.

## 3.9 Inventory: available-to-promise and freshness

- `ATP(distributor, sku) = snapshot units + Σ inventory_ledger deltas` (confirmed orders subtract; cancellations add back). It always uses **the retailer's mapped distributor**.
- `age = business_date − Last_Updated`. The stock is **FRESH** if `age ≤ inventory_max_age_days` (default 2), otherwise **STALE**.
- If stale, every stock statement carries a disclosure: *"As per the distributor's last stock update on 20 Nov, … this will be confirmed before dispatch."* The order is stored with `inventory_basis = STALE`. Whether stale stock may back an order at all is a config switch (`allow_orders_on_stale_inventory`; prototype default `true` with disclosure, production default `false`).

## 3.10 Learning loop

A confirmed order line does the following:

1. Inserts a `purchase_event` (date = business date, the ordered quantity).
2. Writes a ledger debit.
3. Triggers an incremental replenishment and NBA re-run for that retailer (`trigger = ORDER_CONFIRMED`).

After the re-run, the pair's last order date is the business date, so its status becomes NOT_DUE. The observed-interval count `n` becomes 1, so the method becomes OBSERVED_BLENDED. The quantity history gains the new order.

This is asserted in the end-to-end test (doc 05).

## 3.11 Worked example (real rows, business date 2026-11-20)

| Pair | Last order | Last / Prev / Avg mo. | I (days) | Expected | d | Suggested | ATP | Status | Score → tier |
|---|---|---|---:|---|---:|---:|---:|---|---|
| R059 · P001 Parachute 500 ml | 8 Oct | 3 / 4 / 4 | 23 | 31 Oct | −20 | 4 | **0** (D006) | INVENTORY_CONSTRAINED (OOS) | 60 → LOW |
| R059 · P014 Set Wet Gel 250 g | 20 Oct | 5 / 5 / 5 | 30 | 19 Nov | −1 | 5 | 33 | DUE_FOR_REORDER | 80 → MEDIUM |
| R068 · P007 Saffola Gold 5 L | 8 Oct | 9 / 10 / 8 | 34 | 11 Nov | −9 | 10 | 70 (D007) | OVERDUE | 80 → MEDIUM |
| R068 · P015 Set Wet Deo 150 ml | 21 Oct | 1 / 2 / 3 | 10 | 31 Oct | −20 | 2 | 41 | OVERDUE (lapsed) | 40 → LOW |

Generated explanation for the first row:

> "R059 last ordered Parachute Coconut Oil 500 ml on 8 Oct 2026 (3 units, previously 4). At its average of 4 units/month, that order covers about 23 days, so a reorder was expected around 31 Oct. It is 20 days past that. Distributor D006 shows **0 units** (snapshot 20 Nov), so this opportunity cannot be fulfilled now. LOW confidence: timing is consumption-based with no repeat-order history, and the order sizes vary (3 vs 4)."

## 3.12 Configuration (`config/intelligence.yaml`, excerpt)

```yaml
rule_version: "replenishment-1.0 / nba-1.0"
interval: {min_days: 7, max_days: 60, prior_weight_k: 2, lapse_multiple: 2.5}
status:   {approaching_days: 7, due_grace_days: 3}
confidence:
  evidence: {observed_3plus_low_cv: 40, observed_2plus: 30, observed_1: 25, consumption_implied: 20, retailer_frequency: 5}
  cv_max_for_top: 0.35
  qty_consistency: [{max_rel_diff: 0.2, points: 25}, {max_rel_diff: 0.5, points: 15}, {points: 5}]
  recency: [{max_ratio: 1.5, points: 20}, {max_ratio: 2.5, points: 10}, {points: 0}]
  completeness: {full: 15, partial: 5}
  tiers: {high_min: 80, high_requires_observed_intervals: 2, medium_min: 65}
inventory: {max_age_days: 2, allow_orders_on_stale_inventory: true}
nba:
  weights: {urgency: 0.30, value: 0.25, confidence: 0.20, fulfillability: 0.15, segment: 0.10}
  segment_scores: {High: 1.0, Medium: 0.7, "Rural / Semi-urban": 0.5, Low: 0.4}
  attempt_penalty: 5
  tiers: {p1: 70, p2: 50, p3: 35}
  approaching_lead_days: 2
  contact: {min_hours_between_connected: 24, retry_gap_hours: 4, max_attempts_7d: 3, decline_cooldown_days: 3, callback_grace_minutes: 60}
  allow_sales_with_open_complaint: false
  cross_sell_decline_cooldown_days: 30
```
