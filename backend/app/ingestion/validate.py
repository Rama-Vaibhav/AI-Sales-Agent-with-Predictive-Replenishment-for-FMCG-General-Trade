"""Workbook validation: schema, values, keys, relationships and documented data-quality checks.

Severity policy
  ERROR : the workbook cannot be loaded safely (missing columns, bad keys/values, broken FKs,
          unknown DNC value). Ingestion stops and nothing is loaded.
  WARN  : loadable, but behaviour depends on a documented handling rule.
  INFO  : a known characteristic of the data that downstream logic must respect.
`doc_ref` points to the issue table in docs/01_data_analysis.md.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from app.domain.cross_sell_labels import LABEL_RULES, check_label
from app.domain.enums import Severity, StockStatus
from app.ingestion import parsers as P
from app.ingestion.reader import RawWorkbook

EXPECTED_COLUMNS: dict[str, list[str]] = {
    "Retailer_Master": ["Retailer_ID", "Retailer_Name", "City", "State", "Preferred_Language", "Outlet_Type",
                        "Retailer_Segment", "Distributor_ID", "Synthetic_Contact_ID", "Estimated_Monthly_Sales_INR"],
    "Product_Master": ["SKU_ID", "Brand", "Product_Name", "Pack_Size", "Category", "MRP_INR",
                       "Distributor_Billing_Price_INR", "Selling_Unit", "MOQ_Units"],
    "Purchase_History": ["Transaction_ID", "Retailer_ID", "SKU_ID", "Order_Date", "Last_Order_Quantity_Units",
                         "Previous_Order_Quantity_Units", "Average_Monthly_Quantity_Units", "Days_Since_Last_Order"],
    "Distributor_Inventory": ["Distributor_ID", "SKU_ID", "Available_Stock_Units", "Stock_Status", "Last_Updated"],
    "Retailer_Preferences": ["Retailer_ID", "Preferred_Calling_Window", "Preferred_Language", "Preferred_Brands",
                             "Purchase_Frequency_Days", "Typical_Order_Value_INR", "Cross_Sell_Opportunity",
                             "Do_Not_Call_Flag"],
    "Call_Scenarios": ["Scenario_ID", "Scenario_Name", "Retailer_Statement_or_Setup", "Expected_Agent_Behaviour",
                       "Pass_Criteria"],
}
KNOWN_LANGUAGES = {"Hindi", "Tamil", "Gujarati", "Marathi", "Telugu", "Kannada", "Malayalam", "Bengali",
                   "Odia", "Assamese", "English"}
KNOWN_SEGMENTS = {"High", "Medium", "Low", "Rural / Semi-urban"}
KNOWN_OUTLETS = {"Kirana", "General Store", "Mini-mart", "Provision Store"}
KNOWN_STOCK_STATUS = {s.value for s in StockStatus}
README_COUNT_PATTERNS = [
    (r"([\d,]+)\s+retailers", "Retailer_Master", None),
    (r"([\d,]+)\s+SKUs", "Product_Master", None),
    (r"([\d,]+)\s+purchase-history rows", "Purchase_History", None),
    (r"([\d,]+)\s+distributor-SKU inventory rows", "Distributor_Inventory", "DQ01"),
    (r"([\d,]+)\s+preference rows", "Retailer_Preferences", None),
    (r"([\d,]+)\s+test scenarios", "Call_Scenarios", "DQ02"),
]


@dataclass
class Issue:
    code: str
    severity: Severity
    message: str
    sheet: str | None = None
    column: str | None = None
    row_ref: str | None = None
    doc_ref: str | None = None
    details: dict = field(default_factory=dict)


@dataclass
class ParsedWorkbook:
    retailers: list[dict] = field(default_factory=list)
    products: list[dict] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)
    inventory: list[dict] = field(default_factory=list)
    preferences: list[dict] = field(default_factory=list)
    scenarios: list[dict] = field(default_factory=list)


@dataclass
class ValidationResult:
    sha256: str
    issues: list[Issue]
    parsed: ParsedWorkbook
    row_counts: dict[str, int]
    snapshot_date: date | None
    inventory_snapshot_date: date | None

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == Severity.ERROR]

    @property
    def has_errors(self) -> bool:
        return bool(self.errors)

    def codes(self, severity: Severity | None = None) -> set[str]:
        return {i.code for i in self.issues if severity is None or i.severity == severity}


@dataclass
class _ProductView:  # lightweight object for cross-sell label checks
    sku_id: str
    brand: str
    product_name: str
    pack_size_text: str


class _Validator:
    def __init__(self, raw: RawWorkbook, real_today: date, max_inventory_age_days: int, low_stock_max: int):
        self.raw = raw
        self.today = real_today
        self.max_age = max_inventory_age_days
        self.low_stock_max = low_stock_max
        self.issues: list[Issue] = []
        self.text_dates: Counter = Counter()
        self.parsed = ParsedWorkbook()

    # ------------------------------------------------------------------ helpers
    def add(self, code, severity, message, sheet=None, column=None, row=None, doc_ref=None, **details):
        self.issues.append(Issue(code, severity, message, sheet, column,
                                 f"row {row}" if row is not None else None, doc_ref, details))

    def _date(self, sheet: str, column: str):
        def parse(v):
            d, was_text = P.parse_iso_date(v)
            if was_text:
                self.text_dates[f"{sheet}.{column}"] += 1
            return d
        return parse

    def _parse_sheet(self, sheet: str, spec: list[tuple[str, str, object]]) -> list[dict]:
        out = []
        for r in self.raw.sheets[sheet].rows:
            rec, ok = {"_row": r["_row"]}, True
            for key, col, fn in spec:
                try:
                    rec[key] = fn(r.get(col))
                except ValueError as exc:
                    self.add("VALUE_INVALID", Severity.ERROR, f"{col}: {exc}", sheet, col, r["_row"])
                    ok = False
            if ok:
                out.append(rec)
        return out

    # ------------------------------------------------------------------ stages
    def check_schema(self) -> bool:
        ok = True
        for sheet, expected in EXPECTED_COLUMNS.items():
            data = self.raw.sheets.get(sheet)
            if data is None:
                self.add("SCHEMA_MISSING_SHEET", Severity.ERROR, f"Sheet '{sheet}' is missing", sheet)
                ok = False
                continue
            missing = [c for c in expected if c not in data.columns]
            extra = [c for c in data.columns if c not in expected]
            for c in missing:
                self.add("SCHEMA_MISSING_COLUMN", Severity.ERROR, f"Column '{c}' is missing", sheet, c)
                ok = False
            for c in extra:
                self.add("SCHEMA_EXTRA_COLUMN", Severity.WARN, f"Unexpected column '{c}' is ignored", sheet, c)
        return ok

    def dedupe_identical_rows(self) -> None:
        for sheet in EXPECTED_COLUMNS:
            data = self.raw.sheets[sheet]
            seen: dict[tuple, int] = {}
            kept = []
            for r in data.rows:
                key = tuple((c, r.get(c)) for c in data.columns)
                if key in seen:
                    self.add("DUPLICATE_ROW_IDENTICAL", Severity.WARN,
                             f"Row is an exact duplicate of row {seen[key]}; the duplicate is ignored",
                             sheet, row=r["_row"], duplicate_of=seen[key])
                    continue
                seen[key] = r["_row"]
                kept.append(r)
            data.rows = kept

    def parse_all(self) -> None:
        txt, nonneg = P.parse_text, (lambda v: P.parse_int(v, minimum=0))
        pz = self.parsed
        pz.retailers = self._parse_sheet("Retailer_Master", [
            ("retailer_id", "Retailer_ID", txt), ("name", "Retailer_Name", txt), ("city", "City", txt),
            ("state", "State", txt), ("preferred_language", "Preferred_Language", txt),
            ("outlet_type", "Outlet_Type", txt), ("segment", "Retailer_Segment", txt),
            ("distributor_id", "Distributor_ID", txt), ("contact_token", "Synthetic_Contact_ID", txt),
            ("est_monthly_sales_inr", "Estimated_Monthly_Sales_INR", P.parse_money)])
        pz.products = self._parse_sheet("Product_Master", [
            ("sku_id", "SKU_ID", txt), ("brand", "Brand", txt), ("product_name", "Product_Name", txt),
            ("pack_size_text", "Pack_Size", txt), ("pack", "Pack_Size", P.parse_pack_size),
            ("category", "Category", txt), ("mrp_inr", "MRP_INR", P.parse_money),
            ("billing_price_inr", "Distributor_Billing_Price_INR", P.parse_money),
            ("selling_unit", "Selling_Unit", txt), ("moq_units", "MOQ_Units", lambda v: P.parse_int(v, minimum=1))])
        pz.history = self._parse_sheet("Purchase_History", [
            ("transaction_id", "Transaction_ID", txt), ("retailer_id", "Retailer_ID", txt),
            ("sku_id", "SKU_ID", txt), ("order_date", "Order_Date", self._date("Purchase_History", "Order_Date")),
            ("last_qty", "Last_Order_Quantity_Units", nonneg), ("prev_qty", "Previous_Order_Quantity_Units", nonneg),
            ("avg_monthly_qty", "Average_Monthly_Quantity_Units", nonneg),
            ("days_since_source", "Days_Since_Last_Order", nonneg)])
        pz.inventory = self._parse_sheet("Distributor_Inventory", [
            ("distributor_id", "Distributor_ID", txt), ("sku_id", "SKU_ID", txt),
            ("available_units", "Available_Stock_Units", nonneg), ("status_source", "Stock_Status", txt),
            ("snapshot_date", "Last_Updated", self._date("Distributor_Inventory", "Last_Updated"))])
        pz.preferences = self._parse_sheet("Retailer_Preferences", [
            ("retailer_id", "Retailer_ID", txt), ("calling_window_text", "Preferred_Calling_Window", txt),
            ("window", "Preferred_Calling_Window", P.parse_window),
            ("preferred_language", "Preferred_Language", txt),
            ("preferred_brands_text", "Preferred_Brands", txt), ("brands", "Preferred_Brands", P.parse_brand_list),
            ("purchase_frequency_days", "Purchase_Frequency_Days", lambda v: P.parse_int(v, minimum=1)),
            ("typical_order_value_inr", "Typical_Order_Value_INR", P.parse_money),
            ("cross_sell_label", "Cross_Sell_Opportunity", txt),
            ("dnc", "Do_Not_Call_Flag", P.parse_yes_no)])
        pz.scenarios = self._parse_sheet("Call_Scenarios", [
            ("scenario_id", "Scenario_ID", txt), ("name", "Scenario_Name", txt),
            ("setup", "Retailer_Statement_or_Setup", txt), ("expected_behaviour", "Expected_Agent_Behaviour", txt),
            ("pass_criteria", "Pass_Criteria", txt)])

    def check_keys_and_relationships(self) -> None:
        pz = self.parsed

        def unique(rows, key_fn, sheet, label):
            seen: dict = {}
            for r in rows:
                k = key_fn(r)
                if k in seen:
                    self.add("KEY_DUPLICATE", Severity.ERROR, f"Duplicate {label} {k} (also row {seen[k]})",
                             sheet, row=r["_row"], key=str(k))
                else:
                    seen[k] = r["_row"]

        unique(pz.retailers, lambda r: r["retailer_id"], "Retailer_Master", "Retailer_ID")
        unique(pz.retailers, lambda r: r["contact_token"], "Retailer_Master", "Synthetic_Contact_ID")
        unique(pz.products, lambda r: r["sku_id"], "Product_Master", "SKU_ID")
        unique(pz.history, lambda r: r["transaction_id"], "Purchase_History", "Transaction_ID")
        unique(pz.inventory, lambda r: (r["distributor_id"], r["sku_id"], r["snapshot_date"]),
               "Distributor_Inventory", "(Distributor_ID, SKU_ID, Last_Updated)")
        unique(pz.preferences, lambda r: r["retailer_id"], "Retailer_Preferences", "Retailer_ID")
        unique(pz.scenarios, lambda r: r["scenario_id"], "Call_Scenarios", "Scenario_ID")

        # natural key of the snapshot: one row per retailer x SKU
        groups: dict[tuple, list[dict]] = defaultdict(list)
        for r in pz.history:
            groups[(r["retailer_id"], r["sku_id"])].append(r)
        kept: list[dict] = []
        fields = ("order_date", "last_qty", "prev_qty", "avg_monthly_qty", "days_since_source")
        for key, rows in groups.items():
            kept.append(rows[0])
            for dup in rows[1:]:
                if all(dup[f] == rows[0][f] for f in fields):
                    self.add("KEY_NATURAL_DUPLICATE_IDENTICAL", Severity.WARN,
                             f"Retailer {key[0]} x SKU {key[1]} repeated with identical values "
                             f"(transaction {dup['transaction_id']} duplicates {rows[0]['transaction_id']}); "
                             "kept once so it is not double-counted", "Purchase_History", row=dup["_row"])
                else:
                    self.add("KEY_NATURAL_DUPLICATE_CONFLICT", Severity.ERROR,
                             f"Retailer {key[0]} x SKU {key[1]} has conflicting rows "
                             f"({rows[0]['transaction_id']} vs {dup['transaction_id']}); a snapshot cannot "
                             "have two different last orders", "Purchase_History", row=dup["_row"])
        pz.history = sorted(kept, key=lambda r: r["_row"])

        retailer_ids = {r["retailer_id"] for r in pz.retailers}
        sku_ids = {p["sku_id"] for p in pz.products}
        for r in pz.history:
            if r["retailer_id"] not in retailer_ids:
                self.add("FK_MISSING", Severity.ERROR, f"Unknown Retailer_ID {r['retailer_id']}",
                         "Purchase_History", "Retailer_ID", r["_row"])
            if r["sku_id"] not in sku_ids:
                self.add("FK_MISSING", Severity.ERROR, f"Unknown SKU_ID {r['sku_id']}",
                         "Purchase_History", "SKU_ID", r["_row"])
        for r in pz.inventory:
            if r["sku_id"] not in sku_ids:
                self.add("FK_MISSING", Severity.ERROR, f"Unknown SKU_ID {r['sku_id']}",
                         "Distributor_Inventory", "SKU_ID", r["_row"])
        for r in pz.preferences:
            if r["retailer_id"] not in retailer_ids:
                self.add("FK_MISSING", Severity.ERROR, f"Unknown Retailer_ID {r['retailer_id']}",
                         "Retailer_Preferences", "Retailer_ID", r["_row"])
        pref_ids = {r["retailer_id"] for r in pz.preferences}
        for r in pz.retailers:
            if r["retailer_id"] not in pref_ids:
                self.add("PREFERENCES_MISSING", Severity.ERROR,
                         f"Retailer {r['retailer_id']} has no preferences row, so DNC status is unknown",
                         "Retailer_Preferences", row=r["_row"])

        mapped = {r["distributor_id"] for r in pz.retailers}
        inv_dists = {r["distributor_id"] for r in pz.inventory}
        for d in sorted(inv_dists - mapped):
            self.add("INVENTORY_DISTRIBUTOR_UNMAPPED", Severity.INFO,
                     f"Inventory exists for {d}, but no retailer maps to it", "Distributor_Inventory")
        have = {(r["distributor_id"], r["sku_id"]) for r in pz.inventory}
        missing = sorted((d, s) for d in mapped for s in sku_ids if (d, s) not in have)
        if missing:
            self.add("INVENTORY_GRID_INCOMPLETE", Severity.WARN,
                     f"{len(missing)} distributor x SKU pairs have no stock row; they are treated as unavailable",
                     "Distributor_Inventory", pairs=[f"{d}/{s}" for d, s in missing[:50]])

    def check_values(self) -> None:
        pz = self.parsed
        for r in pz.retailers:
            for key, known, col in (("preferred_language", KNOWN_LANGUAGES, "Preferred_Language"),
                                    ("segment", KNOWN_SEGMENTS, "Retailer_Segment"),
                                    ("outlet_type", KNOWN_OUTLETS, "Outlet_Type")):
                if r[key] not in known:
                    self.add("UNKNOWN_VALUE", Severity.WARN, f"Unrecognised {col} '{r[key]}'",
                             "Retailer_Master", col, r["_row"])
        for r in pz.preferences:
            if r["preferred_language"] not in KNOWN_LANGUAGES:
                self.add("UNKNOWN_VALUE", Severity.WARN, f"Unrecognised language '{r['preferred_language']}'",
                         "Retailer_Preferences", "Preferred_Language", r["_row"])
        for r in pz.inventory:
            if r["status_source"] not in KNOWN_STOCK_STATUS:
                self.add("UNKNOWN_VALUE", Severity.WARN, f"Unrecognised Stock_Status '{r['status_source']}'",
                         "Distributor_Inventory", "Stock_Status", r["_row"])
        for r in pz.history:
            if r["last_qty"] == 0 or r["avg_monthly_qty"] == 0:
                self.add("ZERO_QUANTITY", Severity.WARN,
                         "Zero last-order or monthly quantity; this pair falls back to a weaker estimate",
                         "Purchase_History", row=r["_row"])
        ratios = set()
        for p in pz.products:
            if p["billing_price_inr"] > p["mrp_inr"]:
                self.add("PRICE_ABOVE_MRP", Severity.WARN, f"{p['sku_id']} billing price exceeds MRP",
                         "Product_Master", row=p["_row"])
            if p["mrp_inr"] > 0:
                ratios.add((p["billing_price_inr"] / p["mrp_inr"]).quantize(Decimal("0.0001")))
        if len(ratios) == 1 and pz.products:
            ratio = next(iter(ratios))
            self.add("BILLING_PRICE_UNIFORM_RATIO", Severity.INFO,
                     f"Billing price is exactly {ratio * 100:.0f}% of MRP for every SKU (synthetic pricing)",
                     "Product_Master", ratio=str(ratio))

    def derive_dates(self) -> tuple[date | None, date | None]:
        pz = self.parsed
        implied = Counter(r["order_date"] + timedelta(days=r["days_since_source"]) for r in pz.history)
        snapshot = None
        if implied:
            snapshot = implied.most_common(1)[0][0]
            if len(implied) > 1:
                self.add("SNAPSHOT_DATE_INCONSISTENT", Severity.WARN,
                         "Order_Date + Days_Since_Last_Order implies several snapshot dates; the most common is used",
                         "Purchase_History", implied={d.isoformat(): n for d, n in implied.most_common(5)})
        inv_dates = Counter(r["snapshot_date"] for r in pz.inventory)
        inv_snapshot = max(inv_dates) if inv_dates else None
        if len(inv_dates) > 1:
            self.add("INVENTORY_DATE_MULTIPLE", Severity.WARN, "Inventory rows carry different Last_Updated dates",
                     "Distributor_Inventory", dates={d.isoformat(): n for d, n in inv_dates.items()})
        if snapshot is None and inv_snapshot is not None:
            snapshot = inv_snapshot
        if inv_snapshot is not None:
            age = (self.today - inv_snapshot).days
            if age > self.max_age:
                self.add("INVENTORY_SNAPSHOT_AGE", Severity.WARN,
                         f"Inventory snapshot ({inv_snapshot.isoformat()}) is {age} days old against the real date "
                         f"({self.today.isoformat()}). The max age is {self.max_age} days. In 'today' clock mode stock is "
                         "flagged STALE and disclosed. In 'snapshot' mode it is current as of the snapshot date.",
                         "Distributor_Inventory", "Last_Updated", doc_ref="DQ06", age_days=age)
        return snapshot, inv_snapshot

    def check_readme(self) -> None:
        readme = self.raw.readme
        text = " ".join(readme.values())
        records = readme.get("Records", "")
        for pattern, sheet, doc in README_COUNT_PATTERNS:
            m = re.search(pattern, records, re.I)
            if not m:
                continue
            stated = int(m.group(1).replace(",", ""))
            actual = len(self.raw.sheets[sheet].rows) if sheet in self.raw.sheets else 0
            if stated != actual:
                self.add("README_COUNT_MISMATCH", Severity.WARN,
                         f"README states {stated} rows for {sheet}; the sheet has {actual}. The actual rows are used.",
                         sheet, doc_ref=doc, stated=stated, actual=actual)
        all_columns = {c for s in self.raw.sheets.values() for c in s.columns}
        sheet_names = set(self.raw.sheets) | {"README"}
        for token in sorted(set(re.findall(r"\b[A-Z][A-Za-z]*(?:_[A-Za-z]+)+\b", text))):
            if token in all_columns or token in sheet_names:
                continue
            close = sorted(c for c in all_columns if c.startswith(token + "_"))
            if close:
                self.add("README_COLUMN_NAME_MISMATCH", Severity.WARN,
                         f"README refers to '{token}', but the column is named '{close[0]}'", doc_ref="DQ03",
                         readme_name=token, actual_column=close[0])
            else:
                self.add("README_UNKNOWN_REFERENCE", Severity.INFO, f"README refers to unknown name '{token}'",
                         readme_name=token)
        if "phone" in text.lower():
            tokens = [r["contact_token"] for r in self.parsed.retailers]
            if tokens and not any(re.fullmatch(r"\+?\d[\d\s-]{6,}", t) for t in tokens):
                self.add("README_CONTACT_NOT_PHONE", Severity.INFO,
                         "README mentions phone numbers, but Synthetic_Contact_ID holds placeholder tokens "
                         f"(e.g. {tokens[0]}). They are treated as opaque tokens and never dialled.",
                         "Retailer_Master", "Synthetic_Contact_ID", doc_ref="DQ04")
        m = re.search(r"([A-Z][\w ]+?) is represented as (\d+)-litre packs", readme.get("Unit rule", ""))
        if m:
            name, litres = m.group(1).strip(), int(m.group(2))
            others = [p for p in self.parsed.products
                      if p["product_name"].lower() == name.lower() and p["pack"]["base_qty"] != litres * 1000]
            if others:
                self.add("README_UNIT_RULE_CONFLICT", Severity.WARN,
                         f"README says {name} is represented as {litres}-litre packs, but Product_Master also has "
                         + ", ".join(f"{p['sku_id']} ({p['pack_size_text']})" for p in others)
                         + ". A volume request such as '10 litres' needs a pack clarification.",
                         "Product_Master", doc_ref="DQ05", product=name,
                         other_skus=[p["sku_id"] for p in others])
        if "Average_Monthly" not in text:
            self.add("AVG_MONTHLY_WINDOW_UNDOCUMENTED", Severity.INFO,
                     "The averaging window for Average_Monthly_Quantity_Units is not documented, and it may include "
                     "the last order. Quantity backtests carry a leakage caveat.", "Purchase_History",
                     "Average_Monthly_Quantity_Units", doc_ref="DQ08")

    def check_characteristics(self) -> None:
        pz = self.parsed
        pairs = Counter((r["retailer_id"], r["sku_id"]) for r in pz.history)
        if pairs and max(pairs.values()) == 1:
            self.add("HISTORY_IS_SNAPSHOT", Severity.INFO,
                     f"Purchase_History has exactly one row per retailer x SKU ({len(pairs)} pairs) with one dated "
                     "order each, so it is a snapshot, not a transaction log. Per-SKU reorder intervals cannot be "
                     "observed from the workbook.", "Purchase_History", doc_ref="DQ07", pairs=len(pairs))
        names = Counter(r["name"] for r in pz.retailers)
        shared = {n: c for n, c in names.items() if c > 1}
        if shared:
            self.add("RETAILER_NAME_NOT_UNIQUE", Severity.INFO,
                     f"{len(shared)} retailer names are shared by more than one retailer; names are never used as "
                     "identifiers", "Retailer_Master", "Retailer_Name", doc_ref="DQ09",
                     shared=dict(sorted(shared.items())))
        master_lang = {r["retailer_id"]: r["preferred_language"] for r in pz.retailers}
        for p in pz.preferences:
            m = master_lang.get(p["retailer_id"])
            if m is not None and m != p["preferred_language"]:
                self.add("LANGUAGE_MISMATCH", Severity.WARN,
                         f"{p['retailer_id']}: Retailer_Master says {m}, Retailer_Preferences says "
                         f"{p['preferred_language']}. The preferences sheet is used for calling.",
                         "Retailer_Preferences", "Preferred_Language", p["_row"], doc_ref="DQ10")
        # cross-sell labels vs purchase history
        products = [_ProductView(p["sku_id"], p["brand"], p["product_name"], p["pack_size_text"]) for p in pz.products]
        bought: dict[str, set] = defaultdict(set)
        brands_bought: dict[str, set] = defaultdict(set)
        brand_of = {p["sku_id"]: p["brand"] for p in pz.products}
        for r in pz.history:
            bought[r["retailer_id"]].add(r["sku_id"])
            brands_bought[r["retailer_id"]].add(brand_of.get(r["sku_id"], "?"))
        per_label: dict[str, dict] = defaultdict(lambda: {"total": 0, "inconsistent": [], "reasons": Counter()})
        for p in pz.preferences:
            label = p["cross_sell_label"]
            if label not in LABEL_RULES:
                self.add("CROSS_SELL_LABEL_UNKNOWN", Severity.WARN, f"Unrecognised cross-sell label '{label}'",
                         "Retailer_Preferences", "Cross_Sell_Opportunity", p["_row"])
                continue
            res = check_label(label, bought[p["retailer_id"]], products)
            agg = per_label[label]
            agg["total"] += 1
            if not res.consistent:
                agg["inconsistent"].append(p["retailer_id"])
                for reason in res.reasons:
                    agg["reasons"][re.sub(r"\d+ target SKU\(s\): \[.*\]", "target SKU(s)", reason)] += 1
        for label, agg in per_label.items():
            if agg["inconsistent"]:
                self.add("CROSS_SELL_LABEL_INCONSISTENT", Severity.WARN,
                         f"'{label}': {len(agg['inconsistent'])} of {agg['total']} retailers contradict their purchase "
                         "history. The label is treated as a hint and validated before use.",
                         "Retailer_Preferences", "Cross_Sell_Opportunity", doc_ref="DQ11", label=label,
                         inconsistent=len(agg["inconsistent"]), total=agg["total"],
                         reasons=dict(agg["reasons"]), retailers=agg["inconsistent"])
        known_brands = {p["brand"] for p in pz.products}
        gaps = {}
        for p in pz.preferences:
            for b in p["brands"]:
                if b not in known_brands:
                    self.add("PREFERRED_BRAND_UNKNOWN", Severity.WARN, f"Preferred brand '{b}' is not in Product_Master",
                             "Retailer_Preferences", "Preferred_Brands", p["_row"])
            missing = [b for b in p["brands"] if b in known_brands and b not in brands_bought[p["retailer_id"]]]
            if missing:
                gaps[p["retailer_id"]] = missing
        if gaps:
            self.add("PREFERRED_BRAND_NOT_PURCHASED", Severity.INFO,
                     f"{len(gaps)} retailers list a preferred brand with no purchase rows. This is treated as an "
                     "assortment-gap question, never as proof the brand is absent from the shop.",
                     "Retailer_Preferences", "Preferred_Brands", doc_ref="DQ12", retailers=gaps)
        self.add("CALLING_WINDOW_TIMEZONE_UNSPECIFIED", Severity.INFO,
                 "Calling windows have no timezone. Asia/Kolkata is assumed.",
                 "Retailer_Preferences", "Preferred_Calling_Window", doc_ref="DQ14")
        if self.text_dates:
            self.add("DATES_STORED_AS_TEXT", Severity.INFO,
                     "Dates are stored as text, not Excel dates. They are parsed strictly as YYYY-MM-DD.",
                     doc_ref="DQ15", columns=dict(self.text_dates))
        mismatches = []
        for r in pz.inventory:
            derived = derive_stock_status(r["available_units"], self.low_stock_max)
            r["status_derived"] = derived
            if r["status_source"] in KNOWN_STOCK_STATUS and r["status_source"] != derived:
                mismatches.append(r["_row"])
                self.add("STOCK_STATUS_MISMATCH", Severity.WARN,
                         f"Stock_Status '{r['status_source']}' disagrees with {r['available_units']} units "
                         f"(derived '{derived}'). The units are authoritative.", "Distributor_Inventory",
                         "Stock_Status", r["_row"], doc_ref="DQ16")
        if not any("distributor" in s.lower() and "inventory" not in s.lower() for s in self.raw.sheets):
            self.add("NO_DISTRIBUTOR_MASTER", Severity.INFO,
                     "No distributor master sheet. Distributors are derived from IDs and have no other attributes.",
                     doc_ref="DQ17")
        cols = " ".join(c.lower() for s in self.raw.sheets.values() for c in s.columns)
        if not any(w in cols for w in ("tax", "gst", "discount", "delivery", "payment")):
            self.add("NO_COMMERCIAL_TERMS", Severity.INFO,
                     "No tax, discount, delivery or payment terms in the data. Order value = qty x billing price, "
                     "no discounts, no delivery dates promised.", doc_ref="DQ18")
        if not any(w in cols for w in ("case", "box", "carton", "outer")):
            self.add("NO_CASE_PACK_DEFINITION", Severity.INFO,
                     "No box, case or carton definitions, so requests like '2 boxes' always need clarification.",
                     doc_ref="DQ19")
        states_by_dist: dict[str, set] = defaultdict(set)
        for r in pz.retailers:
            states_by_dist[r["distributor_id"]].add(r["state"])
        multi = {d: sorted(s) for d, s in states_by_dist.items() if len(s) > 1}
        if multi:
            self.add("DISTRIBUTOR_MULTI_STATE", Severity.INFO,
                     f"{len(multi)} distributors serve retailers in several states (not geographic), accepted as given",
                     "Retailer_Master", "Distributor_ID", states=multi)


def derive_stock_status(units: int, low_stock_max: int) -> str:
    if units <= 0:
        return StockStatus.OUT.value
    if units <= low_stock_max:
        return StockStatus.LOW.value
    return StockStatus.AVAILABLE.value


def validate_workbook(raw: RawWorkbook, *, real_today: date, max_inventory_age_days: int = 2,
                      low_stock_max: int = 15) -> ValidationResult:
    v = _Validator(raw, real_today, max_inventory_age_days, low_stock_max)
    snapshot = inv_snapshot = None
    if v.check_schema():
        v.dedupe_identical_rows()
        v.parse_all()
        v.check_keys_and_relationships()
        v.check_values()
        snapshot, inv_snapshot = v.derive_dates()
        v.check_readme()
        v.check_characteristics()
    counts = {name: len(s.rows) for name, s in raw.sheets.items()}
    counts["Purchase_History_unique_pairs"] = len(v.parsed.history)
    return ValidationResult(raw.sha256, v.issues, v.parsed, counts, snapshot, inv_snapshot)
