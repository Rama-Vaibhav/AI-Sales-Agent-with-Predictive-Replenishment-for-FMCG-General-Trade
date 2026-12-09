"""Pydantic response/request contracts. Money is Decimal (serialised as a string in JSON)."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- system
class ProviderStatusOut(_Out):
    llm: dict
    voice: dict
    telephony: dict


class ClockOut(_Out):
    mode: str
    source: str
    now: datetime
    business_date: date
    snapshot_date: date | None
    timezone: str
    note: str | None = None


class ClockUpdateIn(BaseModel):
    mode: Literal["snapshot", "today", "fixed"] | None = None  # None clears the operator override
    fixed_datetime: str | None = None


class HealthOut(_Out):
    status: str
    database: str
    active_ingestion_run_id: int | None
    snapshot_date: date | None
    clock: ClockOut | None
    providers: ProviderStatusOut
    startup_ingestion_error: str | None = None
    startup_intelligence_error: str | None = None


class IssueOut(_Out):
    id: int
    code: str
    doc_ref: str | None
    severity: str
    sheet: str | None
    column: str | None
    row_ref: str | None
    message: str
    details: dict


class IngestionRunOut(_Out):
    id: int
    source_file: str
    file_sha256: str
    started_at: datetime
    finished_at: datetime | None
    status: str
    is_active: bool
    snapshot_date: date | None
    inventory_snapshot_date: date | None
    row_counts: dict
    error_count: int
    warning_count: int
    info_count: int


class DataQualityOut(_Out):
    run: IngestionRunOut | None
    issues: list[IssueOut]


# ---------------------------------------------------------------- retailers
class DncEntryOut(_Out):
    is_dnc: bool
    source: str
    reason: str | None
    call_id: str | None
    created_at: datetime


class DncStatusOut(_Out):
    is_dnc: bool
    source: str | None
    since: datetime | None
    reason: str | None


class RetailerSummaryOut(_Out):
    retailer_id: str
    name: str
    city: str
    state: str
    segment: str
    outlet_type: str
    preferred_language: str
    distributor_id: str
    calling_window: str | None
    dnc: bool


class PreferencesOut(_Out):
    calling_window: str
    window_start: str
    window_end: str
    preferred_language: str
    preferred_brands: list[str]
    purchase_frequency_days: int
    typical_order_value_inr: Decimal
    cross_sell_label: str
    dnc_flag_in_workbook: bool


class RetailerDetailOut(_Out):
    retailer_id: str
    name: str
    city: str
    state: str
    preferred_language: str
    outlet_type: str
    segment: str
    contact_token: str
    est_monthly_sales_inr: Decimal
    distributor: dict
    preferences: PreferencesOut
    dnc: DncStatusOut
    dnc_history: list[DncEntryOut]


class HistoryRowOut(_Out):
    transaction_id: str
    sku_id: str
    brand: str
    product_name: str
    pack_size: str
    category: str
    selling_unit: str
    billing_price_inr: Decimal
    order_date: date
    last_order_qty: int
    previous_order_qty: int
    avg_monthly_qty: int
    days_since_last_order: int
    days_since_last_order_source: int


class PurchaseEventOut(_Out):
    id: int
    sku_id: str
    event_date: date
    quantity_units: int
    source: str
    source_ref: str


class RetailerHistoryOut(_Out):
    retailer_id: str
    business_date: date
    note: str
    rows: list[HistoryRowOut]
    events: list[PurchaseEventOut]


# ---------------------------------------------------------------- catalogue / inventory
class ProductOut(_Out):
    sku_id: str
    brand: str
    product_name: str
    pack_size_text: str
    pack_base_qty: int
    pack_base_uom: str
    category: str
    mrp_inr: Decimal
    billing_price_inr: Decimal
    selling_unit: str
    moq_units: int


class ProductCandidateOut(_Out):
    product: ProductOut
    score: int
    matched: list[str]


class ProductSearchOut(_Out):
    query: str
    ambiguous: bool
    candidates: list[ProductCandidateOut]


class InventoryOut(_Out):
    distributor_id: str
    sku_id: str
    snapshot_units: int
    reserved_units: int
    atp_units: int
    stock_status: str
    snapshot_date: date | None
    business_date: date
    age_days: int | None
    freshness: str
    is_fresh: bool
    disclosure: str


class RetailerInventoryOut(InventoryOut):
    retailer_id: str
    product: ProductOut


class DistributorOut(_Out):
    distributor_id: str
    display_name: str
    retailer_count: int
    out_of_stock_skus: int
    low_stock_skus: int


# ---------------------------------------------------------------- intelligence
class RunOut(_Out):
    run_id: int
    kind: str
    trigger: str
    scope: str
    business_date: date
    business_now: datetime | None
    rule_version: str
    config_hash: str
    input_fingerprint: str | None
    started_at: datetime
    finished_at: datetime | None
    status: str
    counts: dict
    error: str | None


class PredictionOut(_Out):
    id: int
    run_id: int
    retailer_id: str
    retailer_name: str | None = None
    segment: str | None = None
    city: str | None = None
    sku_id: str
    product: str | None = None
    brand: str | None = None
    category: str | None = None
    selling_unit: str | None = None
    distributor_id: str
    last_order_date: date | None
    interval_days: int | None
    interval_method: str
    n_observed_intervals: int
    expected_reorder_date: date | None
    days_since_last_order: int | None
    days_until_due: int | None
    is_lapsed: bool
    suggested_qty: int | None
    fulfillable_qty: int | None
    qty_basis: dict
    confidence_score: int
    confidence_level: str
    timing_status: str
    replenishment_status: str
    atp_units: int | None
    stock_status: str | None
    inventory_fresh: bool
    opportunity_value_inr: Decimal | None
    fulfillable_value_inr: Decimal | None
    explanation: str
    factors: dict
    rule_version: str
    is_current: bool
    predicted_at: datetime


class PredictionPageOut(_Out):
    total: int
    limit: int
    offset: int
    run: RunOut | None
    business_date: date
    items: list[PredictionOut]


class PredictionSummaryOut(_Out):
    run: RunOut | None
    business_date: date
    pairs: int
    replenishment_status: dict
    timing_status: dict
    confidence: dict
    method: dict
    lapsed: int
    stale_inventory_pairs: int
    constrained_out_of_stock: int
    opportunity_value_inr: Decimal
    fulfillable_value_inr: Decimal
    constrained_gap_value_inr: Decimal
    confidence_note: str


class PairDetailOut(_Out):
    current: PredictionOut | None
    history: list[PredictionOut]


class RunRequestIn(BaseModel):
    retailer_id: str | None = None


class NbaOpportunityOut(_Out):
    prediction_id: int
    sku_id: str
    product: str
    timing_status: str
    replenishment_status: str
    days_until_due: int | None
    suggested_qty: int | None
    fulfillable_qty: int | None
    atp_units: int | None
    confidence_level: str
    inventory_fresh: bool


class NbaOut(_Out):
    id: int
    run_id: int
    retailer_id: str
    retailer_name: str
    city: str
    segment: str
    preferred_language: str
    distributor_id: str
    action: str
    objectives: list[str]
    priority_score: int | None
    priority_tier: str | None
    recommended_contact_at: datetime | None
    contact_window: str | None
    queue_section: str
    can_start_call: bool
    eligibility: dict
    score_breakdown: dict
    supporting_prediction_ids: list
    exclusion_reasons: list
    explanation: str
    status: str
    generated_at: datetime
    expires_at: datetime | None
    cross_sell: dict | None
    fulfillable_value_inr: Decimal | None
    opportunities: list[NbaOpportunityOut]


class NbaQueueSummaryOut(_Out):
    run: RunOut | None
    business_now: datetime
    sections: dict
    actions: dict
    tiers: dict
    note: str


class NbaDetailOut(_Out):
    current: NbaOut | None
    history: list[NbaOut]


class AssortmentOut(_Out):
    id: int
    sku_id: str
    product: str | None = None
    kind: str
    source_label: str | None
    rationale: str
    suggested_qty: int | None
    atp_units: int | None
    rank: int


class RetailerIntelligenceOut(_Out):
    retailer_id: str
    business_date: date
    snapshot: dict | None
    predictions: list[PredictionOut]
    next_best_action: NbaOut | None
    assortment_opportunities: list[AssortmentOut]


# ---------------------------------------------------------------- orders
class DraftCreateIn(BaseModel):
    retailer_id: str
    call_id: str | None = None


class DraftItemIn(BaseModel):
    sku_id: str
    quantity_units: int | None = None
    quantity_expression: str | None = None


class DraftItemPatchIn(BaseModel):
    quantity_units: int | None = None
    quantity_expression: str | None = None


class ConfirmIn(BaseModel):
    summary_version: int
    confirmation_message_id: int | None = None
    affirmation_quote: str | None = None
    operator_note: str | None = None


class CancelIn(BaseModel):
    reason: str


class DraftItemOut(_Out):
    id: int
    sku_id: str
    product: str | None = None
    quantity_units: int
    original_expression: str | None
    unit_interpretation: str | None
    unit_price_inr: Decimal
    line_total_inr: Decimal
    inventory_check: dict
    source: str


class DraftOut(_Out):
    id: int
    call_id: str | None
    retailer_id: str
    distributor_id: str
    status: str
    version: int
    last_summary_version: int | None
    total_inr: Decimal
    items: list[DraftItemOut]
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------- exceptions
class CallbackIn(BaseModel):
    retailer_id: str
    requested_text: str | None = None
    scheduled_for: datetime | None = None
    reason: str | None = None


class ComplaintIn(BaseModel):
    retailer_id: str
    category: str
    description: str
    related_order_ref: str | None = None


class EscalationIn(BaseModel):
    retailer_id: str
    reason: str
    details: str | None = None


class StatusPatchIn(BaseModel):
    status: str
    note: str | None = None


class DncClearIn(BaseModel):
    reason: str
