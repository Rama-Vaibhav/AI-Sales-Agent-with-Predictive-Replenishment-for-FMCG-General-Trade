/** Response shapes used by the console (subset of the OpenAPI schema at /docs). Money is a decimal string. */

export type Money = string;

export interface ClockState {
  mode: "snapshot" | "today" | "fixed";
  source: string;
  now: string;
  business_date: string;
  snapshot_date: string | null;
  timezone: string;
  note: string | null;
}

export interface ProviderStatus {
  llm: { configured: string; effective: "gemini" | "anthropic" | "rule_based"; model: string | null; key_present: boolean;
    fallback_reason: string | null };
  voice: { configured: string; effective: "sarvam" | "browser" | "none"; key_present: boolean;
    fallback_reason: string | null; stt_model: string | null; tts_model: string | null };
  telephony: { mode: string; note: string };
}

export interface Health {
  status: string;
  database: string;
  snapshot_date: string | null;
  clock: ClockState;
  providers: ProviderStatus;
  startup_ingestion_error: string | null;
  startup_intelligence_error: string | null;
}

export interface RunOut {
  run_id: number;
  kind: string;
  trigger: string;
  scope: string | null;
  business_date: string;
  business_now: string | null;
  rule_version: string;
  config_hash: string;
  started_at: string;
  finished_at: string | null;
  status: string;
  counts: Record<string, unknown>;
  error: string | null;
}

export interface Tile {
  key: string;
  label: string;
  value: number | string | null;
  unit: string | null;
  source: string;
  definition: string;
}

export interface Overview {
  business_now: string;
  business_date: string;
  tiles: Tile[];
  note: string;
}

export interface Funnel {
  source: string;
  stages: { key: string; label: string; count: number }[];
  outcomes: Record<string, number>;
  languages: Record<string, number>;
  engines: Record<string, number>;
}

export interface DistributorRow {
  distributor_id: string;
  retailers: number;
  skus_stocked: number;
  skus_in_stock: number;
  skus_out_of_stock: number;
  snapshot_units: number;
  reserved_units: number;
  atp_units: number;
  utilisation: number | null;
  confirmed_orders: number;
  order_value_inr: Money;
  fulfillable_opportunity_inr: Money;
}

export interface RecommendationStats {
  feedback: { kind: string; ACCEPTED: number; DECLINED: number; DEFERRED: number; total: number;
    acceptance_rate: number | null }[];
  order_lines_by_source: { source: string; lines: number; units: number; value_inr: Money }[];
  confirmed_order_lines: number;
  definitions: Record<string, string>;
}

export interface Prediction {
  id: number;
  retailer_id: string;
  retailer_name: string;
  segment: string;
  city: string;
  sku_id: string;
  product: string;
  brand: string;
  category: string;
  selling_unit: string;
  distributor_id: string;
  last_order_date: string | null;
  interval_days: number | null;
  interval_method: string;
  n_observed_intervals: number;
  expected_reorder_date: string | null;
  days_since_last_order: number | null;
  days_until_due: number | null;
  is_lapsed: boolean;
  suggested_qty: number | null;
  fulfillable_qty: number | null;
  qty_basis: Record<string, unknown>;
  confidence_score: number | null;
  confidence_level: string;
  timing_status: string;
  replenishment_status: string;
  atp_units: number | null;
  stock_status: string | null;
  inventory_fresh: boolean;
  opportunity_value_inr: Money | null;
  fulfillable_value_inr: Money | null;
  explanation: string;
  factors: Record<string, unknown>;
  rule_version: string;
  predicted_at: string;
}

export interface PredictionPage {
  total: number;
  limit: number;
  offset: number;
  run: RunOut | null;
  business_date: string;
  items: Prediction[];
}

export interface PredictionSummary {
  run: RunOut | null;
  business_date: string;
  pairs: number;
  replenishment_status: Record<string, number>;
  timing_status: Record<string, number>;
  confidence: Record<string, number>;
  method: Record<string, number>;
  lapsed: number;
  stale_inventory_pairs: number;
  constrained_out_of_stock: number;
  opportunity_value_inr: Money;
  fulfillable_value_inr: Money;
  constrained_gap_value_inr: Money;
  confidence_note: string;
}

export interface Opportunity {
  prediction_id: number;
  sku_id: string;
  product: string;
  timing_status: string;
  replenishment_status: string;
  days_until_due: number | null;
  suggested_qty: number | null;
  fulfillable_qty: number | null;
  atp_units: number | null;
  confidence_level: string;
  inventory_fresh: boolean;
}

export interface CrossSell {
  sku_id: string;
  kind: string;
  rationale: string;
  trial_qty: number;
  atp_units: number;
  stock_status: string;
  talking_point: string;
  source_label: string;
}

export interface Nba {
  id: number;
  retailer_id: string;
  retailer_name: string;
  city: string;
  segment: string;
  preferred_language: string;
  distributor_id: string;
  action: string;
  objectives: string[];
  priority_score: number | null;
  priority_tier: string | null;
  recommended_contact_at: string | null;
  contact_window: string | null;
  queue_section: string;
  can_start_call: boolean;
  eligibility: Record<string, unknown>;
  score_breakdown: Record<string, unknown>;
  exclusion_reasons: string[];
  explanation: string;
  status: string;
  generated_at: string;
  expires_at: string | null;
  cross_sell: CrossSell | null;
  fulfillable_value_inr: Money | null;
  opportunities: Opportunity[];
}

export interface NbaSummary {
  run: RunOut | null;
  business_now: string;
  sections: Record<string, number>;
  actions: Record<string, number>;
  tiers: Record<string, number>;
  note: string;
}

export interface Retailer {
  retailer_id: string;
  name: string;
  city: string;
  state: string;
  segment: string;
  outlet_type: string;
  preferred_language: string;
  distributor_id: string;
  calling_window: string;
  dnc: boolean;
}

export interface RetailerDetail {
  retailer_id: string;
  name: string;
  city: string;
  state: string;
  preferred_language: string;
  outlet_type: string;
  segment: string;
  est_monthly_sales_inr: Money;
  distributor: { distributor_id: string; display_name: string };
  preferences: { calling_window: string; preferred_language: string; preferred_brands: string[];
    purchase_frequency_days: number; typical_order_value_inr: Money; cross_sell_label: string;
    dnc_flag_in_workbook: boolean };
  dnc: { is_dnc: boolean; source: string | null; since: string | null; reason: string | null };
  dnc_history: { is_dnc: boolean; source: string; reason: string | null; created_at: string; call_id: string | null }[];
}

export interface HistoryRow {
  transaction_id: string;
  sku_id: string;
  brand: string;
  product_name: string;
  pack_size: string;
  category: string;
  selling_unit: string;
  billing_price_inr: Money;
  order_date: string | null;
  last_order_qty: number;
  previous_order_qty: number | null;
  avg_monthly_qty: number | null;
  days_since_last_order: number | null;
  days_since_last_order_source: string;
}

export interface RetailerHistory {
  retailer_id: string;
  business_date: string;
  note: string;
  rows: HistoryRow[];
  events: { id: number; sku_id: string; event_date: string; quantity_units: number; source: string;
    source_ref: string }[];
}

export interface RetailerIntelligence {
  retailer_id: string;
  business_date: string;
  snapshot: { opportunity_count: number; due_count: number; overdue_count: number; constrained_count: number;
    fulfillable_value_inr: Money; constrained_value_inr: Money; summary: Record<string, unknown> } | null;
  predictions: Prediction[];
  next_best_action: Nba | null;
  assortment_opportunities: { id: number; sku_id: string; product: string; kind: string; source_label: string;
    rationale: string; suggested_qty: number | null; atp_units: number | null; rank: number }[];
}

export interface InventoryRow {
  distributor_id: string;
  sku_id: string;
  snapshot_units: number;
  reserved_units: number;
  atp_units: number;
  stock_status: string;
  snapshot_date: string | null;
  freshness: string;
  is_fresh: boolean;
  disclosure: string;
}

export interface OrderLine {
  sku_id: string;
  product: string;
  brand: string;
  pack: string;
  quantity_units: number;
  unit: string;
  unit_price_inr: Money;
  line_total_inr: Money;
  original_expression: string | null;
}

export interface Order {
  order_id: string;
  retailer_id: string;
  retailer_name: string;
  distributor_id: string;
  call_id: string | null;
  draft_id: number;
  draft_version: number;
  lines: OrderLine[];
  item_count: number;
  total_inr: Money;
  currency: string;
  price_basis: string;
  status: "CONFIRMED" | "CANCELLED";
  business_date: string;
  confirmed_at: string;
  confirmed_by: string;
  confirmation_quote: string | null;
  confirmation_message_id: number | null;
  inventory_basis: string;
  idempotency_key: string;
  cancelled_at: string | null;
  cancel_reason: string | null;
  data_note: string;
}

export interface DraftSummary {
  id: number;
  call_id: string | null;
  retailer_id: string;
  distributor_id: string;
  status: string;
  version: number;
  last_summary_version: number | null;
  total_inr: Money;
  items: { sku_id: string; product?: string; quantity_units: number; line_total_inr: Money }[];
  created_at: string;
  updated_at: string;
}

export interface Message {
  id: number;
  seq: number;
  role: "agent" | "retailer" | "tool" | "system";
  text: string | null;
  language: string | null;
  english_gloss: string | null;
  stt_confidence: number | null;
  tool_name: string | null;
  tool_args: Record<string, unknown> | null;
  tool_result: Record<string, unknown> | null;
  state_before: string | null;
  state_after: string | null;
  /** how many tools the engine may call after this message's state change (0 once the call has ended) */
  tools_active_after?: number | null;
  created_at: string;
}

export interface CallDraft {
  id: number;
  status: string;
  version: number;
  last_summary_version: number | null;
  lines: { sku_id: string; product: string; quantity_units: number; unit?: string; original_expression: string | null;
    unit_price_inr: Money; line_total_inr: Money; source?: string }[];
  total_inr: Money;
}

export interface CallView {
  call_id: string;
  retailer_id: string;
  retailer_name: string;
  state: string;
  outcome: string | null;
  ended: boolean;
  verified: boolean;
  language_initial: string;
  language_current: string;
  llm_provider: string;
  voice_provider: string;
  mode_badge: string;
  simulated: boolean;
  telephony_note: string;
  started_at: string;
  ended_at: string | null;
  business_started_at: string | null;
  allowed_tools: string[];
  context_snapshot: {
    retailer: Record<string, unknown>;
    distributor_id: string;
    business_date: string;
    inventory_basis: string;
    nba: Record<string, unknown> | null;
    replenishment_opportunities: Record<string, unknown>[];
    cross_sell_candidate: Record<string, unknown> | null;
    frequent_products: Record<string, unknown>[];
    open_items: Record<string, unknown>;
    data_note: string;
  };
  session: Record<string, unknown>;
  messages: Message[];
  transitions: { from: string; to: string; trigger: string; at: string }[];
  drafts: CallDraft[];
  orders: Order[];
  data_note: string;
}

export interface CallListItem {
  call_id: string;
  retailer_id: string;
  state: string;
  outcome: string | null;
  llm_provider: string;
  started_at: string;
  ended_at: string | null;
  business_started_at: string | null;
  turns: number;
  orders: number;
  simulated: boolean;
}

export interface VoiceCapabilities {
  provider: { configured: string; effective: "sarvam" | "browser" | "none"; fallback_reason: string | null;
    stt_model: string | null; tts_model: string | null; tts_speaker: string | null };
  max_upload_mb: number;
  languages: { code: string; name: string; sarvam_code: string; sarvam_stt: boolean; sarvam_tts: boolean;
    speech_in: string; speech_out: string }[];
  notes: string[];
}

export interface SpeechOut {
  message_id: number;
  mime: string;
  clips: string[];
  language: string | null;
  model: string;
  speaker: string;
}

export interface AudioTurnOut {
  stt: { provider: string; model: string; mode: string; transcript: string; heard: boolean;
    language_code: string | null; language_probability: number | null; confidence: null };
  call: CallView;
  speech: SpeechOut | null;
  speech_error: { code: string; message: string } | null;
}

export interface Callback {
  id: number;
  retailer_id: string;
  retailer_name: string;
  call_id: string | null;
  requested_text: string | null;
  scheduled_for: string;
  status: string;
  reason: string | null;
  created_at: string;
  business_at: string | null;
  resolved_at: string | null;
}

export interface CaseRow {
  id: number;
  retailer_id: string;
  retailer_name: string;
  call_id: string | null;
  status: string;
  created_at: string;
  business_at: string | null;
  resolved_at: string | null;
  category?: string;
  description?: string;
  related_order_ref?: string | null;
  resolution_note?: string | null;
  reason?: string;
  details?: string | null;
}

export interface DncView {
  effective: { retailer_id: string; retailer_name: string; is_dnc: boolean; source: string; since: string;
    reason: string | null }[];
  registry: { id: number; retailer_id: string; retailer_name: string; is_dnc: boolean; source: string;
    reason: string | null; call_id: string | null; created_at: string }[];
  note: string;
}

export interface Insight {
  id: number;
  retailer_id: string;
  retailer_name: string;
  call_id: string | null;
  insight_type: string;
  text: string;
  created_at: string;
}

export interface Feedback {
  id: number;
  retailer_id: string;
  retailer_name: string;
  call_id: string | null;
  sku_id: string;
  kind: string;
  outcome: string;
  note: string | null;
  created_at: string;
}

export interface IngestionRun {
  id: number;
  source_file: string;
  file_sha256: string;
  started_at: string;
  finished_at: string | null;
  status: string;
  is_active: boolean;
  snapshot_date: string | null;
  inventory_snapshot_date: string | null;
  row_counts: Record<string, number>;
  error_count: number;
  warning_count: number;
  info_count: number;
}

export interface DataQuality {
  run: IngestionRun | null;
  issues: { id: number; code: string; doc_ref: string | null; severity: string; sheet: string | null;
    column: string | null; row_ref: string | null; message: string; details: Record<string, unknown> }[];
}

export interface Evaluation {
  run_id: number | null;
  quantity_backtest: Record<string, unknown> | null;
  timing_backtest: Record<string, unknown> | null;
  diagnostics: Record<string, unknown> | null;
  outcome_checks: { label: string; count: number; rows: unknown[] } | null;
}

// ---------------------------------------------------------------- live agent dashboard
export interface BlockedReason { code: string; message: string; retry_after?: string | null }

export interface DashboardRetailer {
  retailer_id: string;
  name: string;
  city: string;
  state: string;
  segment: string;
  outlet_type: string;
  distributor_id: string;
  language: string;
  language_name: string;
  sarvam_code: string;
  stt_available: boolean;
  tts_available: boolean;
  window: string | null;
  window_start: string | null;
  window_end: string | null;
  eligible: boolean;
  blocked_reasons: BlockedReason[];
  nba: { action: string; priority_score: number | null; tier: string | null; urgency: number | null;
    explanation: string } | null;
  live_call_id: string | null;
}

export interface DashboardRetailers { clock: ClockState; retailers: DashboardRetailer[] }

export interface ScenarioHint {
  scenario_id: string;
  name: string;
  setup: string;
  expected_behaviour: string;
  pass_criteria: string;
  sample_line: string | null;
}

export interface ScenarioHints { identity_line: string; scenarios: ScenarioHint[] }

export interface AuditRow {
  id: number;
  at: string;
  actor: string;
  action: string;
  entity_type: string | null;
  entity_id: string | null;
  payload: Record<string, unknown>;
}

export interface Timings { stt_ms?: number | null; llm_ms?: number | null; tts_ms?: number | null }
