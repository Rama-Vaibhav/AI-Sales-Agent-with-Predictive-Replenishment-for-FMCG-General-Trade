"""Prototype activity: purchase facts, inventory ledger, DNC registry, calls, orders,
exceptions, system settings and audit. Source reference tables are never mutated."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, enum_type
from app.db.types import Money, UTCDateTime, utcnow
from app.domain.enums import (
    Actor,
    CallbackStatus,
    CallOutcome,
    CallState,
    CaseStatus,
    ComplaintCategory,
    DncSource,
    DraftStatus,
    EscalationReason,
    FeedbackKind,
    FeedbackOutcome,
    InsightType,
    InventoryBasis,
    LedgerReason,
    OrderStatus,
    PurchaseEventSource,
)

# --------------------------------------------------------------------------- facts / ledger


class PurchaseEvent(Base):
    """Dated purchases used by the prediction engine. Drafts never appear here."""

    __tablename__ = "purchase_events"
    __table_args__ = (
        UniqueConstraint("source", "source_ref", "sku_id"),
        Index("ix_purchase_events_pair_date", "retailer_id", "sku_id", "event_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"))
    sku_id: Mapped[str] = mapped_column(ForeignKey("products.sku_id"))
    event_date: Mapped[date] = mapped_column(Date)
    quantity_units: Mapped[int] = mapped_column(Integer)
    source: Mapped[PurchaseEventSource] = mapped_column(enum_type(PurchaseEventSource))
    source_ref: Mapped[str] = mapped_column(String(40))  # transaction_id or order_id
    order_id: Mapped[str | None] = mapped_column(ForeignKey("orders.order_id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class InventoryLedger(Base):
    """Signed stock movements since the snapshot. ATP = snapshot units + sum(delta)."""

    __tablename__ = "inventory_ledger"
    __table_args__ = (Index("ix_inventory_ledger_dist_sku", "distributor_id", "sku_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    distributor_id: Mapped[str] = mapped_column(ForeignKey("distributors.distributor_id"))
    sku_id: Mapped[str] = mapped_column(ForeignKey("products.sku_id"))
    delta_units: Mapped[int] = mapped_column(Integer)
    reason: Mapped[LedgerReason] = mapped_column(enum_type(LedgerReason))
    order_id: Mapped[str | None] = mapped_column(ForeignKey("orders.order_id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class DncRegistry(Base):
    """Append-only consent record. Effective DNC = most recent entry for the retailer."""

    __tablename__ = "dnc_registry"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    is_dnc: Mapped[bool] = mapped_column(Boolean)
    source: Mapped[DncSource] = mapped_column(enum_type(DncSource))
    reason: Mapped[str | None] = mapped_column(Text)
    call_id: Mapped[str | None] = mapped_column(ForeignKey("call_sessions.call_id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class RetailerPreferenceUpdate(Base):
    __tablename__ = "retailer_preference_updates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    field: Mapped[str] = mapped_column(String(60))
    old_value: Mapped[str | None] = mapped_column(String(200))
    new_value: Mapped[str] = mapped_column(String(200))
    call_id: Mapped[str | None] = mapped_column(ForeignKey("call_sessions.call_id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


# --------------------------------------------------------------------------- calls


class CallSession(Base):
    __tablename__ = "call_sessions"

    call_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    nba_id: Mapped[int | None] = mapped_column(ForeignKey("next_best_actions.id"))
    initiated_by: Mapped[str] = mapped_column(String(60), default="operator")
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    business_started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    state: Mapped[CallState] = mapped_column(enum_type(CallState), default=CallState.IDLE)
    outcome: Mapped[CallOutcome | None] = mapped_column(enum_type(CallOutcome))
    language_initial: Mapped[str] = mapped_column(String(40))
    language_current: Mapped[str] = mapped_column(String(40))
    verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    context_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    session_data: Mapped[dict] = mapped_column(JSON, default=dict)
    llm_provider: Mapped[str | None] = mapped_column(String(40))
    voice_provider: Mapped[str | None] = mapped_column(String(40))
    llm_failure_count: Mapped[int] = mapped_column(Integer, default=0)

    messages: Mapped[list[ConversationMessage]] = relationship(order_by="ConversationMessage.seq")


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"
    __table_args__ = (UniqueConstraint("call_id", "seq"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    call_id: Mapped[str] = mapped_column(ForeignKey("call_sessions.call_id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(20))  # agent | retailer | system | tool
    text: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(40))
    english_gloss: Mapped[str | None] = mapped_column(Text)
    stt_confidence: Mapped[float | None] = mapped_column(Float)
    tool_name: Mapped[str | None] = mapped_column(String(60))
    tool_args: Mapped[dict | None] = mapped_column(JSON)
    tool_result: Mapped[dict | None] = mapped_column(JSON)
    state_before: Mapped[str | None] = mapped_column(String(40))
    state_after: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class CallStateTransition(Base):
    __tablename__ = "call_state_transitions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    call_id: Mapped[str] = mapped_column(ForeignKey("call_sessions.call_id"), index=True)
    from_state: Mapped[str] = mapped_column(String(40))
    to_state: Mapped[str] = mapped_column(String(40))
    trigger: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


# --------------------------------------------------------------------------- orders


class OrderDraft(Base):
    __tablename__ = "order_drafts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    call_id: Mapped[str | None] = mapped_column(ForeignKey("call_sessions.call_id"), index=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    distributor_id: Mapped[str] = mapped_column(ForeignKey("distributors.distributor_id"))
    status: Mapped[DraftStatus] = mapped_column(enum_type(DraftStatus), default=DraftStatus.OPEN)
    version: Mapped[int] = mapped_column(Integer, default=1)
    last_summary_version: Mapped[int | None] = mapped_column(Integer)
    last_summary_message_id: Mapped[int | None] = mapped_column(ForeignKey("conversation_messages.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    items: Mapped[list[OrderDraftItem]] = relationship(
        back_populates="draft", cascade="all, delete-orphan", order_by="OrderDraftItem.id"
    )


class OrderDraftItem(Base):
    __tablename__ = "order_draft_items"
    __table_args__ = (UniqueConstraint("draft_id", "sku_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    draft_id: Mapped[int] = mapped_column(ForeignKey("order_drafts.id"), index=True)
    sku_id: Mapped[str] = mapped_column(ForeignKey("products.sku_id"))
    quantity_units: Mapped[int] = mapped_column(Integer)
    original_expression: Mapped[str | None] = mapped_column(String(200))
    unit_interpretation: Mapped[str | None] = mapped_column(String(200))
    unit_price_inr: Mapped[Decimal] = mapped_column(Money)
    line_total_inr: Mapped[Decimal] = mapped_column(Money)
    inventory_check: Mapped[dict] = mapped_column(JSON, default=dict)
    source: Mapped[str] = mapped_column(String(40), default="RETAILER_REQUEST")
    recommendation_ref: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    draft: Mapped[OrderDraft] = relationship(back_populates="items")


class Order(Base):
    __tablename__ = "orders"

    order_id: Mapped[str] = mapped_column(String(30), primary_key=True)
    draft_id: Mapped[int] = mapped_column(ForeignKey("order_drafts.id"), unique=True)
    draft_version: Mapped[int] = mapped_column(Integer)
    call_id: Mapped[str | None] = mapped_column(ForeignKey("call_sessions.call_id"), index=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    distributor_id: Mapped[str] = mapped_column(ForeignKey("distributors.distributor_id"), index=True)
    status: Mapped[OrderStatus] = mapped_column(enum_type(OrderStatus))
    total_inr: Mapped[Decimal] = mapped_column(Money)
    item_count: Mapped[int] = mapped_column(Integer)
    idempotency_key: Mapped[str] = mapped_column(String(80), unique=True)
    confirmation_message_id: Mapped[int | None] = mapped_column(ForeignKey("conversation_messages.id"))
    confirmation_quote: Mapped[str | None] = mapped_column(Text)
    confirmed_by: Mapped[str] = mapped_column(String(40), default="retailer_on_call")
    inventory_basis: Mapped[InventoryBasis] = mapped_column(enum_type(InventoryBasis))
    business_date: Mapped[date] = mapped_column(Date)
    confirmed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    cancelled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cancel_reason: Mapped[str | None] = mapped_column(Text)

    items: Mapped[list[OrderItem]] = relationship(order_by="OrderItem.id")


class OrderItem(Base):
    __tablename__ = "order_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.order_id"), index=True)
    sku_id: Mapped[str] = mapped_column(ForeignKey("products.sku_id"))
    quantity_units: Mapped[int] = mapped_column(Integer)
    unit_price_inr: Mapped[Decimal] = mapped_column(Money)
    line_total_inr: Mapped[Decimal] = mapped_column(Money)
    original_expression: Mapped[str | None] = mapped_column(String(200))


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    endpoint: Mapped[str] = mapped_column(String(120))
    request_hash: Mapped[str] = mapped_column(String(64))
    response: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


# --------------------------------------------------------------------------- exceptions


class CallbackTask(Base):
    __tablename__ = "callback_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    call_id: Mapped[str | None] = mapped_column(ForeignKey("call_sessions.call_id"))
    requested_text: Mapped[str | None] = mapped_column(String(200))
    scheduled_for: Mapped[datetime] = mapped_column(UTCDateTime)
    status: Mapped[CallbackStatus] = mapped_column(enum_type(CallbackStatus), default=CallbackStatus.PENDING)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    business_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # business-clock time
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Complaint(Base):
    __tablename__ = "complaints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    call_id: Mapped[str | None] = mapped_column(ForeignKey("call_sessions.call_id"))
    category: Mapped[ComplaintCategory] = mapped_column(enum_type(ComplaintCategory))
    description: Mapped[str] = mapped_column(Text)
    related_order_ref: Mapped[str | None] = mapped_column(String(60))
    status: Mapped[CaseStatus] = mapped_column(enum_type(CaseStatus), default=CaseStatus.OPEN)
    resolution_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    business_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # business-clock time
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Escalation(Base):
    __tablename__ = "escalations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    call_id: Mapped[str | None] = mapped_column(ForeignKey("call_sessions.call_id"))
    reason: Mapped[EscalationReason] = mapped_column(enum_type(EscalationReason))
    details: Mapped[str | None] = mapped_column(Text)
    status: Mapped[CaseStatus] = mapped_column(enum_type(CaseStatus), default=CaseStatus.OPEN)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    business_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # business-clock time
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class MarketInsight(Base):
    __tablename__ = "market_insights"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    call_id: Mapped[str | None] = mapped_column(ForeignKey("call_sessions.call_id"))
    insight_type: Mapped[InsightType] = mapped_column(enum_type(InsightType))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    business_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # business-clock time


class RecommendationFeedback(Base):
    __tablename__ = "recommendation_feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    call_id: Mapped[str | None] = mapped_column(ForeignKey("call_sessions.call_id"))
    sku_id: Mapped[str] = mapped_column(ForeignKey("products.sku_id"))
    kind: Mapped[FeedbackKind] = mapped_column(enum_type(FeedbackKind))
    outcome: Mapped[FeedbackOutcome] = mapped_column(enum_type(FeedbackOutcome))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    business_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # business-clock time


# --------------------------------------------------------------------------- system & audit


class SystemSetting(Base):
    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_logs_entity", "entity_type", "entity_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    actor: Mapped[Actor] = mapped_column(enum_type(Actor))
    action: Mapped[str] = mapped_column(String(80), index=True)
    entity_type: Mapped[str | None] = mapped_column(String(60))
    entity_id: Mapped[str | None] = mapped_column(String(80))
    call_id: Mapped[str | None] = mapped_column(String(36), index=True)
    correlation_id: Mapped[str | None] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
