# 01 · Workbook Data Analysis, Data Dictionary and Data Quality

Source: `Marico_Synthetic_Data.xlsx` (7 worksheets), profiled on 2026-12-09.
All records are **synthetic and illustrative**. They are not actual Marico internal data, and nothing in this project presents them as such.

The source workbook is never modified. Phase 2 ingestion copies it into the database, tagging each row with an ingestion-run ID and its source row number.

---

## 1.1 Sheet inventory

| Sheet | Data rows | Cols | Grain | Key |
|---|---:|---:|---|---|
| README | 9 (key/value) | 2 | Usage rules | — |
| Retailer_Master | 100 | 10 | One row per retailer | `Retailer_ID` |
| Product_Master | 20 | 9 | One row per SKU | `SKU_ID` |
| Purchase_History | 1,000 | 8 | **One row per retailer × SKU (a snapshot, not a transaction log)** | `Transaction_ID`; natural key `(Retailer_ID, SKU_ID)` is unique |
| Distributor_Inventory | 200 | 5 | One row per distributor × SKU (complete 10 × 20 grid) | `(Distributor_ID, SKU_ID)` |
| Retailer_Preferences | 100 | 8 | 1:1 with retailer | `Retailer_ID` |
| Call_Scenarios | 19 | 5 | One test scenario per row | `Scenario_ID` (CS01–CS19) |

**Integrity checks (all pass):** every foreign key resolves, there are no null cells, no full-row duplicates and no duplicate primary keys. Every date is ISO `YYYY-MM-DD` **text**, not an Excel date type.

## 1.2 Source relationships

```mermaid
erDiagram
    Retailer_Master ||--|| Retailer_Preferences : "Retailer_ID (1:1)"
    Retailer_Master ||--o{ Purchase_History : "Retailer_ID"
    Product_Master ||--o{ Purchase_History : "SKU_ID"
    Retailer_Master }o--|| DISTRIBUTOR_derived : "Distributor_ID"
    DISTRIBUTOR_derived ||--o{ Distributor_Inventory : "Distributor_ID"
    Product_Master ||--o{ Distributor_Inventory : "SKU_ID"
```

There is no distributor sheet. The `distributors` table is derived from the ten distinct IDs, and those IDs carry no other attributes.

---

## 1.3 Data dictionary

### Retailer_Master (100 rows)

| Column | Type → target | Meaning | Observed values | Notes |
|---|---|---|---|---|
| Retailer_ID | text → `VARCHAR(8)` PK | Retailer key | R001–R100 | Unique |
| Retailer_Name | text | Store name | 78 distinct names for 100 retailers | **Not an identifier.** 20 names are shared, e.g. "Mahalaxmi Mart" ×3 |
| City | text | City | 20 cities × 5 retailers | Each city maps to exactly one state |
| State | text | State | 15 states | |
| Preferred_Language | text → enum | Language to open the call in | Hindi 30, Tamil 15, Gujarati 10, Marathi 10, Telugu 10, Kannada 5, Malayalam 5, Bengali 5, Odia 5, Assamese 5 | No retailer prefers English |
| Outlet_Type | text → enum | Outlet format | Kirana 27, General Store 26, Mini-mart 25, Provision Store 22 | |
| Retailer_Segment | text → enum | Value segment | Medium 49, Low 23, High 16, Rural / Semi-urban 12 | Tracks monthly sales bands (below) |
| Distributor_ID | text → FK | Mapped distributor | D001–D010, 10 retailers each | **The only distributor whose stock may be used** |
| Synthetic_Contact_ID | text → unique | Contact token | TEST-0001…TEST-0100 | A placeholder, not a phone number |
| Estimated_Monthly_Sales_INR | int → `NUMERIC(12,2)` | Whole-store monthly sales | 20,161–347,772 (median 112,294) | Total store sales, not Marico sales |

Monthly sales by segment: High 195k–348k, Medium 81k–178k, Low 27k–77k, Rural / Semi-urban 20k–64k.

### Product_Master (20 rows)

| Column | Type → target | Meaning | Observed values | Notes |
|---|---|---|---|---|
| SKU_ID | text PK | SKU key | P001–P020 | |
| Brand | text | Brand | Parachute 6, Saffola 8, Livon 2, Set Wet 2, Nihar 2 | |
| Product_Name | text | Product line | 13 distinct names | One name can cover several packs, e.g. Parachute Coconut Oil 200 ml / 500 ml / 1 litre. **Pack size is needed to pick a SKU** |
| Pack_Size | text → parsed `pack_qty` + `pack_uom` + `pack_base_qty` (ml or g) | Contents of one sellable unit | 40 g … 5 litre | Parsed at ingestion. The original text is kept |
| Category | text → enum | Category | Coconut oil 7, Personal care 5, Foods 5, Edible oil 3 | P016 Parachute Hair Cream is Personal care |
| MRP_INR | int → `NUMERIC(10,2)` | Maximum retail price | 20–1,025 | **Reference only** |
| Distributor_Billing_Price_INR | int → `NUMERIC(10,2)` | Price for order value | 16–820 | **Exactly 80% of MRP for every SKU.** Used for all order maths |
| Selling_Unit | text | What one unit is | piece 16, 1-litre pack 2 (P006, P008), 5-litre pack 1 (P007), sachet 1 (P011) | No box or case definitions exist anywhere |
| MOQ_Units | int | Minimum order quantity | 1 for all SKUs | Validation is still implemented generically |

### Purchase_History (1,000 rows)

| Column | Type → target | Meaning | Observed values | Notes |
|---|---|---|---|---|
| Transaction_ID | text PK | Row key | T00001–T01000 | The name suggests a transaction, but each row is a retailer × SKU summary |
| Retailer_ID | FK | | All 100 retailers, **exactly 10 SKUs each** | |
| SKU_ID | FK | | Each SKU is bought by 43–57 retailers | |
| Order_Date | ISO text → `DATE` | Date of the **most recent** order for this pair | 2026-10-06 … 2026-11-13 | One dated event per pair |
| Last_Order_Quantity_Units | int | Quantity in that order | 1–45 (median 8) | Sellable units |
| Previous_Order_Quantity_Units | int | Quantity in the order before it | 1–45 (median 8) | **Undated** |
| Average_Monthly_Quantity_Units | int | Average monthly offtake | 1–35 (median 9) | Averaging window not documented; may include the last order |
| Days_Since_Last_Order | int | Age of the last order | 7–45 | Equals `2026-11-20 − Order_Date` on **all 1,000 rows** |

### Distributor_Inventory (200 rows)

| Column | Type → target | Meaning | Observed values | Notes |
|---|---|---|---|---|
| Distributor_ID | FK | | D001–D010 × 20 SKUs each | Complete grid |
| SKU_ID | FK | | | |
| Available_Stock_Units | int | Units in stock at snapshot | 0–180 (median 39.5) | **Authoritative quantity** |
| Stock_Status | text | Status label | Available 141, Low stock 43, Out of stock 16 | Matches the rule 0 → Out, 1–15 → Low, ≥16 → Available exactly (no conflicts) |
| Last_Updated | ISO text → `DATE` | Snapshot date | `2026-11-20` on all rows | No time part. **19 days old on 2026-12-09** |

### Retailer_Preferences (100 rows)

| Column | Type → target | Meaning | Observed values | Notes |
|---|---|---|---|---|
| Retailer_ID | PK / FK | | 1:1 with master | |
| Preferred_Calling_Window | `HH:MM-HH:MM` text → `window_start`, `window_end` (TIME) | Permitted calling window | 17:00–19:00 (40), 12:00–14:00 (29), 15:00–17:00 (19), 10:00–12:00 (12) | No timezone given (assumed IST). 40% of retailers share the evening window |
| Preferred_Language | text | | Same as Retailer_Master for all 100 | Duplicated attribute; the consistency check passes |
| Preferred_Brands | comma-separated text → child table | Brands the retailer favours | 2–4 brands, any order | Parsed into a set |
| Purchase_Frequency_Days | int | **How often the retailer places any order** | 4–33 (median 16) | Not a per-SKU interval (see F3) |
| Typical_Order_Value_INR | int | Typical order value | 1,212–17,615 (median 5,946) | About 42% of the value of all ten SKUs' last orders, so a typical order covers a subset of SKUs |
| Cross_Sell_Opportunity | text → enum | Cross-sell hint | No clear opportunity 23, Parachute 200→500 ml trade-up 23, Saffola Gold replenishment 22, Livon / Set Wet personal care cross-sell 19, Saffola Oats cross-sell 13 | Often contradicts purchase history (DQ11) |
| Do_Not_Call_Flag | "Yes"/"No" → bool | Do-not-call (DNC) | Yes = 3 (R001, R025, R082) | **Hard restriction** |

### Call_Scenarios (19 rows)

`Scenario_ID`, `Scenario_Name`, `Retailer_Statement_or_Setup`, `Expected_Agent_Behaviour`, `Pass_Criteria`, all free text. The scenarios are CS01–CS19. Each becomes an automated test that asserts on backend state ([05_testing_and_plan.md](05_testing_and_plan.md)).

---

## 1.4 Structural findings that shape the design

| # | Finding | Evidence | Design consequence |
|---|---|---|---|
| F1 | **Purchase_History is a snapshot, not a transaction log** | Exactly one row per retailer × SKU (1,000 pairs) and one `Order_Date` per pair. The previous order is undated | No observed per-SKU reorder interval can be computed from the workbook, and the timing of a reorder cannot be backtested. The prediction design has to be honest about this (doc 03) |
| F2 | **One implied snapshot date: 2026-11-20** | `Order_Date + Days_Since_Last_Order` gives 2026-11-20 on all 1,000 rows. Every inventory `Last_Updated` is also 2026-11-20 | A configurable **business clock** (§1.6). Days-since is recomputed against it |
| F3 | **Retailer-level `Purchase_Frequency_Days` is not a SKU reorder interval** | Median 16 days, against a median per-SKU cover of 25.7 days. 72% of pairs are older than the retailer's frequency. Correlation with monthly quantity is −0.71 (high-volume retailers order more often) | It is used as the retailer's *order-occasion cadence* (when to call), and as a last-resort fallback only |
| F4 | **A per-SKU, consumption-implied cover can be computed** | `Last_Order_Qty ÷ (Avg_Monthly_Qty / 30)` gives 10–39 days, all plausible | Primary interval estimator for workbook-only pairs |
| F5 | `Days_Since_Last_Order` is random with respect to quantities | \|r\| ≤ 0.03 against every quantity field | Status mix is an artefact of the synthetic data. This is stated in the analytics |
| F6 | **Stock is contested** | In 112 of 200 distributor × SKU rows, stock is below the sum of the mapped retailers' last-order quantities. 16 rows are out of stock, and every one of them has retailers who buy that SKU | Available-to-promise (ATP) is reduced as prototype orders confirm; the snapshot itself is never edited. Inventory-constrained status is needed |
| F7 | Distributors are not geographic | Each distributor serves 7–8 states. D001 covers Rajasthan, UP, Delhi, MP, Gujarat, Maharashtra and Tamil Nadu. Odd- and even-numbered IDs split the states between them | Accepted as given. Noted as unrealistic |
| F8 | Billing price is a flat 80% of MRP | All 20 SKUs | Informational |

---

## 1.5 Data quality issues and README discrepancies

| ID | Issue | Evidence | Handling |
|---|---|---|---|
| DQ01 | README says *"100 distributor-SKU inventory rows"* | The sheet has **200** rows (10 distributors × 20 SKUs) | Load all 200 and document the difference |
| DQ02 | README and challenge doc say *20 test scenarios* | The sheet has **19** (CS01–CS19) | Test all 19 and add the challenge doc's surprise scenarios separately. **No CS20 is invented** |
| DQ03 | README column names differ from the sheet: *Available_Stock*, *Distributor_Billing_Price* | Actual names are `Available_Stock_Units` and `Distributor_Billing_Price_INR` | Ingestion validates the actual schema by exact name |
| DQ04 | README says *"Phone numbers are synthetic placeholders"* | The sheet holds `Synthetic_Contact_ID` tokens (TEST-0001), not phone numbers | Treated as an opaque contact token. The simulated dialler only displays it. No real number is used anywhere |
| DQ05 | README unit rule: *"Saffola Gold is represented as 1-litre packs; 10 litres = 10 units"* | Product_Master also has **P007 Saffola Gold 5-litre pack**, which 45 retailers buy | "10 litres of Saffola Gold" can mean 10 × P006 or 2 × P007, so the agent asks which pack. Litres-to-packs maths uses only the `Pack_Size` field; box or case conversions are never assumed |
| DQ06 | README calls inventory *"the current synthetic stock snapshot"* | `Last_Updated` = 2026-11-20, which is 19 days stale on 2026-12-09 | Business clock plus a configurable freshness threshold. Stale stock is disclosed to the retailer (doc 03 §3.9) |
| DQ07 | The `Transaction_ID` name implies a transaction log | It is a per-pair summary (F1) | Stored as `purchase_history_snapshot`. A dated `purchase_events` table is derived from it |
| DQ08 | The window behind `Average_Monthly_Quantity_Units` is undocumented | It may include the last order | The quantity backtest carries a leakage caveat (doc 03 §3.6) |
| DQ09 | Duplicate retailer names | 20 names are shared by 2–3 retailers | Never identify a retailer by name alone. Use ID plus contact token. Verification is per call |
| DQ10 | `Preferred_Language` appears in two sheets | Currently identical | Retailer_Preferences is the calling source. Ingestion flags any mismatch |
| DQ11 | **`Cross_Sell_Opportunity` labels contradict purchase history** | *Parachute 200→500 ml trade-up* (23): 11 retailers don't buy 200 ml and 11 already buy 500 ml. *Saffola Gold replenishment* (22): 4 have no Saffola Gold history. *Saffola Oats cross-sell* (13): **all 13 already buy oats**. *Livon / Set Wet cross-sell* (19): 17 already buy one of them | Labels are a **hint**. Each is checked against history and stock before use (doc 03 §3.8) |
| DQ12 | Preferred brands with no purchase rows | 32 retailers | Recorded as an *assortment-gap hypothesis*. The agent asks; it never claims the retailer doesn't stock the brand |
| DQ13 | The challenge doc's "Sharma ji" example doesn't match the data | The closest match, **R001 Sharma Traders, is Do_Not_Call = Yes**, has no Parachute 500 ml history, and its Saffola Gold is the 5-litre pack | R001 must be blocked, which is a good live demo. The demo uses eligible retailers instead (R059 Sharma Agency, R068 Sharma Kirana Store) |
| DQ14 | Calling-window timezone not stated | — | Assume Asia/Kolkata |
| DQ15 | Dates stored as text | — | Strict ISO parsing. Any other format is rejected and logged |
| DQ16 | `Stock_Status` is derivable from units | No conflicts today | Status is re-derived from units (the authority); disagreements are flagged |
| DQ17 | No distributor master | — | `distributors` derived from IDs, labelled *"Distributor D001 (synthetic)"* |
| DQ18 | No tax, discount, delivery or payment terms | — | Order value = quantity × billing price. No discounts. No delivery dates promised |
| DQ19 | No box, case or outer pack definitions | — | "2 boxes" always triggers a unit clarification (CS07) |

Ingestion writes each issue to `data_quality_issues` with severity INFO, WARN or ERROR, and the dashboard shows them on a Data Quality page. Any ERROR stops the load. Every issue above except DQ13 is detected automatically. The generated report is [data_validation_report.md](data_validation_report.md).

---

## 1.6 Data assumptions

| ID | Assumption |
|---|---|
| A01 | The workbook is read-only source data. The database holds a traceable copy (ingestion-run ID, file SHA-256, source row numbers). |
| A02 | Snapshot date = **2026-11-20**, derived from the data (F2) rather than hard-coded. Ingestion re-derives it and fails if rows disagree. |
| A03 | **Business clock.** All intelligence, calling-window checks and stock-freshness checks use a configurable clock. In `snapshot` mode (the default) the business date is the snapshot date and the time of day is real IST, or set on the demo clock. In `today` mode it is the real date: stock becomes 19 days stale and almost every pair turns overdue. Both modes are supported, and the UI always shows which one is active. |
| A04 | Each Purchase_History row yields **one dated purchase event** (`Order_Date`, `Last_Order_Quantity_Units`). `Previous_Order_Quantity_Units` is quantity evidence only and is never used for timing. |
| A05 | All quantities are sellable units (README). |
| A06 | `Available_Stock_Units` is authoritative. **ATP = snapshot units − units in prototype orders confirmed since the snapshot**, tracked in a ledger table. The snapshot is never edited. |
| A07 | Calling windows are IST. A retailer is called only inside its window, or at a callback time the retailer explicitly asked for. |
| A08 | DNC = `Do_Not_Call_Flag = "Yes"` OR any later DNC request. DNC entries are append-only, and **the AI agent can never lift DNC**. |
| A09 | Prices are illustrative INR. Tax treatment is unspecified, so no tax is computed. |
| A10 | English is not any retailer's preferred language but is fully supported mid-call (CS05). |
| A11 | Duplicate names are expected. Identity is the retailer ID plus a verified answer on the call. |
