"""Intelligence outputs. Append-only: new runs flip `is_current` / status, never overwrite rows."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Boolean, Date, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, enum_type
from app.db.types import Money, UTCDateTime, utcnow
from app.domain.enums import (
    ConfidenceLevel,
    IntervalMethod,
    NbaAction,
    NbaStatus,
    OpportunityKind,
    ReplenishmentStatus,
    RunKind,
    RunStatus,
    RunTrigger,
    TimingStatus,
)


class IntelligenceRunLog(Base):
    __tablename__ = "intelligence_run_logs"

    run_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[RunKind] = mapped_column(enum_type(RunKind))
    trigger: Mapped[RunTrigger] = mapped_column(enum_type(RunTrigger))
    scope: Mapped[str] = mapped_column(String(40), default="ALL")  # ALL or a retailer_id
    business_date: Mapped[date] = mapped_column(Date)
    business_now: Mapped[datetime | None] = mapped_column(UTCDateTime)
    rule_version: Mapped[str] = mapped_column(String(80))
    config_hash: Mapped[str] = mapped_column(String(32))
    input_fingerprint: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    status: Mapped[RunStatus] = mapped_column(enum_type(RunStatus), default=RunStatus.RUNNING)
    counts: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text)


class ReplenishmentPrediction(Base):
    __tablename__ = "replenishment_predictions"
    __table_args__ = (
        Index("ix_repl_pred_current", "retailer_id", "sku_id", "is_current"),
        Index("ix_repl_pred_status", "replenishment_status", "is_current"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("intelligence_run_logs.run_id"), index=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"))
    sku_id: Mapped[str] = mapped_column(ForeignKey("products.sku_id"))
    distributor_id: Mapped[str] = mapped_column(ForeignKey("distributors.distributor_id"))
    last_order_date: Mapped[date | None] = mapped_column(Date)
    interval_days: Mapped[int | None] = mapped_column(Integer)
    interval_method: Mapped[IntervalMethod] = mapped_column(enum_type(IntervalMethod))
    n_observed_intervals: Mapped[int] = mapped_column(Integer, default=0)
    expected_reorder_date: Mapped[date | None] = mapped_column(Date)
    days_since_last_order: Mapped[int | None] = mapped_column(Integer)
    days_until_due: Mapped[int | None] = mapped_column(Integer)
    is_lapsed: Mapped[bool] = mapped_column(Boolean, default=False)
    suggested_qty: Mapped[int | None] = mapped_column(Integer)
    fulfillable_qty: Mapped[int | None] = mapped_column(Integer)
    qty_basis: Mapped[dict] = mapped_column(JSON, default=dict)
    confidence_score: Mapped[int] = mapped_column(Integer)
    confidence_level: Mapped[ConfidenceLevel] = mapped_column(enum_type(ConfidenceLevel))
    timing_status: Mapped[TimingStatus] = mapped_column(enum_type(TimingStatus))
    replenishment_status: Mapped[ReplenishmentStatus] = mapped_column(enum_type(ReplenishmentStatus))
    atp_units: Mapped[int | None] = mapped_column(Integer)
    stock_status: Mapped[str | None] = mapped_column(String(30))
    inventory_fresh: Mapped[bool] = mapped_column(Boolean, default=True)
    opportunity_value_inr: Mapped[Decimal | None] = mapped_column(Money)
    fulfillable_value_inr: Mapped[Decimal | None] = mapped_column(Money)
    explanation: Mapped[str] = mapped_column(Text)
    factors: Mapped[dict] = mapped_column(JSON, default=dict)
    rule_version: Mapped[str] = mapped_column(String(80))
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    predicted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ReplenishmentPredictionEvaluation(Base):
    __tablename__ = "replenishment_prediction_evaluations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("intelligence_run_logs.run_id"), index=True)
    evaluation_type: Mapped[str] = mapped_column(String(30))  # BACKTEST_TIMING | BACKTEST_QTY | OUTCOME
    retailer_id: Mapped[str | None] = mapped_column(ForeignKey("retailers.retailer_id"))
    sku_id: Mapped[str | None] = mapped_column(ForeignKey("products.sku_id"))
    prediction_id: Mapped[int | None] = mapped_column(ForeignKey("replenishment_predictions.id"))
    method: Mapped[str | None] = mapped_column(String(40))
    predicted_date: Mapped[date | None] = mapped_column(Date)
    actual_date: Mapped[date | None] = mapped_column(Date)
    error_days: Mapped[int | None] = mapped_column(Integer)
    predicted_qty: Mapped[float | None] = mapped_column(Float)
    actual_qty: Mapped[int | None] = mapped_column(Integer)
    qty_error: Mapped[float | None] = mapped_column(Float)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class NextBestAction(Base):
    __tablename__ = "next_best_actions"
    __table_args__ = (
        Index("ix_nba_current", "retailer_id", "status"),
        Index("ix_nba_queue", "status", "recommended_contact_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("intelligence_run_logs.run_id"), index=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"))
    action: Mapped[NbaAction] = mapped_column(enum_type(NbaAction))
    objectives: Mapped[list] = mapped_column(JSON, default=list)
    priority_score: Mapped[int | None] = mapped_column(Integer)
    priority_tier: Mapped[str | None] = mapped_column(String(4))
    recommended_contact_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    contact_window: Mapped[str | None] = mapped_column(String(20))
    eligibility: Mapped[dict] = mapped_column(JSON, default=dict)
    score_breakdown: Mapped[dict] = mapped_column(JSON, default=dict)
    supporting_prediction_ids: Mapped[list] = mapped_column(JSON, default=list)
    exclusion_reasons: Mapped[list] = mapped_column(JSON, default=list)
    explanation: Mapped[str] = mapped_column(Text)
    status: Mapped[NbaStatus] = mapped_column(enum_type(NbaStatus), default=NbaStatus.CURRENT)
    generated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class RetailerIntelligenceSnapshot(Base):
    __tablename__ = "retailer_intelligence_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("intelligence_run_logs.run_id"), index=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    opportunity_count: Mapped[int] = mapped_column(Integer, default=0)
    due_count: Mapped[int] = mapped_column(Integer, default=0)
    overdue_count: Mapped[int] = mapped_column(Integer, default=0)
    constrained_count: Mapped[int] = mapped_column(Integer, default=0)
    fulfillable_value_inr: Mapped[Decimal | None] = mapped_column(Money)
    constrained_value_inr: Mapped[Decimal | None] = mapped_column(Money)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class AssortmentOpportunity(Base):
    __tablename__ = "assortment_opportunities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("intelligence_run_logs.run_id"), index=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    sku_id: Mapped[str] = mapped_column(ForeignKey("products.sku_id"))
    kind: Mapped[OpportunityKind] = mapped_column(enum_type(OpportunityKind))
    source_label: Mapped[str | None] = mapped_column(String(120))
    rationale: Mapped[str] = mapped_column(Text)
    suggested_qty: Mapped[int | None] = mapped_column(Integer)
    atp_units: Mapped[int | None] = mapped_column(Integer)
    rank: Mapped[int] = mapped_column(Integer, default=1)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
