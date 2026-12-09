# Data Validation Report

Generated automatically by the ingestion pipeline (`app/ingestion/validate.py`). All workbook data is synthetic and illustrative.

| Field | Value |
|---|---|
| Ingestion run | 1 |
| Status | **SUCCESS** |
| Source file | `Marico_Synthetic_Data.xlsx` |
| SHA-256 | `ae0c07a92988e2ae…` |
| Derived snapshot date | 2026-11-20 |
| Inventory Last_Updated | 2026-11-20 |
| Issues | 0 error · 10 warning · 12 info |

## Row counts

| Sheet | Rows loaded |
|---|---:|
| Retailer_Master | 100 |
| Product_Master | 20 |
| Purchase_History | 1000 |
| Distributor_Inventory | 200 |
| Retailer_Preferences | 100 |
| Call_Scenarios | 19 |
| Purchase_History_unique_pairs | 1000 |

## Issues

`Doc` refers to the issue table in [01_data_analysis.md](01_data_analysis.md).

| Severity | Code | Doc | Where | Finding |
|---|---|---|---|---|
| WARN | `README_COUNT_MISMATCH` | DQ01 | Distributor_Inventory | README states 100 rows for Distributor_Inventory; the sheet has 200. The actual rows are used. |
| WARN | `README_COUNT_MISMATCH` | DQ02 | Call_Scenarios | README states 20 rows for Call_Scenarios; the sheet has 19. The actual rows are used. |
| WARN | `README_COLUMN_NAME_MISMATCH` | DQ03 | — | README refers to 'Available_Stock', but the column is named 'Available_Stock_Units' |
| WARN | `README_COLUMN_NAME_MISMATCH` | DQ03 | — | README refers to 'Distributor_Billing_Price', but the column is named 'Distributor_Billing_Price_INR' |
| WARN | `README_UNIT_RULE_CONFLICT` | DQ05 | Product_Master | README says Saffola Gold is represented as 1-litre packs, but Product_Master also has P007 (5 litre). A volume request such as '10 litres' needs a pack clarification. |
| WARN | `INVENTORY_SNAPSHOT_AGE` | DQ06 | Distributor_Inventory · Last_Updated | Inventory snapshot (2026-11-20) is 19 days old against the real date (2026-12-09). The max age is 2 days. In 'today' clock mode stock is flagged STALE and disclosed. In 'snapshot' mode it is current as of the snapshot date. |
| WARN | `CROSS_SELL_LABEL_INCONSISTENT` | DQ11 | Retailer_Preferences · Cross_Sell_Opportunity | 'Saffola Gold replenishment': 4 of 22 retailers contradict their purchase history. The label is treated as a hint and validated before use. |
| WARN | `CROSS_SELL_LABEL_INCONSISTENT` | DQ11 | Retailer_Preferences · Cross_Sell_Opportunity | 'Livon / Set Wet personal care cross-sell': 17 of 19 retailers contradict their purchase history. The label is treated as a hint and validated before use. |
| WARN | `CROSS_SELL_LABEL_INCONSISTENT` | DQ11 | Retailer_Preferences · Cross_Sell_Opportunity | 'Saffola Oats cross-sell': 13 of 13 retailers contradict their purchase history. The label is treated as a hint and validated before use. |
| WARN | `CROSS_SELL_LABEL_INCONSISTENT` | DQ11 | Retailer_Preferences · Cross_Sell_Opportunity | 'Parachute 200 ml to 500 ml trade-up': 17 of 23 retailers contradict their purchase history. The label is treated as a hint and validated before use. |
| INFO | `README_CONTACT_NOT_PHONE` | DQ04 | Retailer_Master · Synthetic_Contact_ID | README mentions phone numbers, but Synthetic_Contact_ID holds placeholder tokens (e.g. TEST-0001). They are treated as opaque tokens and never dialled. |
| INFO | `HISTORY_IS_SNAPSHOT` | DQ07 | Purchase_History | Purchase_History has exactly one row per retailer x SKU (1000 pairs) with one dated order each, so it is a snapshot, not a transaction log. Per-SKU reorder intervals cannot be observed from the workbook. |
| INFO | `AVG_MONTHLY_WINDOW_UNDOCUMENTED` | DQ08 | Purchase_History · Average_Monthly_Quantity_Units | The averaging window for Average_Monthly_Quantity_Units is not documented, and it may include the last order. Quantity backtests carry a leakage caveat. |
| INFO | `RETAILER_NAME_NOT_UNIQUE` | DQ09 | Retailer_Master · Retailer_Name | 20 retailer names are shared by more than one retailer; names are never used as identifiers |
| INFO | `PREFERRED_BRAND_NOT_PURCHASED` | DQ12 | Retailer_Preferences · Preferred_Brands | 32 retailers list a preferred brand with no purchase rows. This is treated as an assortment-gap question, never as proof the brand is absent from the shop. |
| INFO | `CALLING_WINDOW_TIMEZONE_UNSPECIFIED` | DQ14 | Retailer_Preferences · Preferred_Calling_Window | Calling windows have no timezone. Asia/Kolkata is assumed. |
| INFO | `DATES_STORED_AS_TEXT` | DQ15 | — | Dates are stored as text, not Excel dates. They are parsed strictly as YYYY-MM-DD. |
| INFO | `NO_DISTRIBUTOR_MASTER` | DQ17 | — | No distributor master sheet. Distributors are derived from IDs and have no other attributes. |
| INFO | `NO_COMMERCIAL_TERMS` | DQ18 | — | No tax, discount, delivery or payment terms in the data. Order value = qty x billing price, no discounts, no delivery dates promised. |
| INFO | `NO_CASE_PACK_DEFINITION` | DQ19 | — | No box, case or carton definitions, so requests like '2 boxes' always need clarification. |
| INFO | `BILLING_PRICE_UNIFORM_RATIO` |  | Product_Master | Billing price is exactly 80% of MRP for every SKU (synthetic pricing) |
| INFO | `DISTRIBUTOR_MULTI_STATE` |  | Retailer_Master · Distributor_ID | 10 distributors serve retailers in several states (not geographic), accepted as given |

## Not detectable from the workbook (documented manually)

- **DQ13**: the challenge document's example retailer 'Sharma ji' best matches R001 Sharma Traders, which is Do-Not-Call. The demo uses eligible retailers instead.
