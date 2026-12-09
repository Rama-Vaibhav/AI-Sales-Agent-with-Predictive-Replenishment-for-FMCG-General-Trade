"""Reference data loaded from the workbook. Read-only after ingestion."""
from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    ForeignKey,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, enum_type
from app.db.types import Money, UTCDateTime, utcnow
from app.domain.enums import IngestionStatus, Severity


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_file: Mapped[str] = mapped_column(String(500))
    file_sha256: Mapped[str] = mapped_column(String(64), index=True)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    status: Mapped[IngestionStatus] = mapped_column(enum_type(IngestionStatus))
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    snapshot_date: Mapped[date | None] = mapped_column(Date)
    inventory_snapshot_date: Mapped[date | None] = mapped_column(Date)
    row_counts: Mapped[dict] = mapped_column(JSON, default=dict)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    warning_count: Mapped[int] = mapped_column(Integer, default=0)
    info_count: Mapped[int] = mapped_column(Integer, default=0)

    issues: Mapped[list[DataQualityIssue]] = relationship(back_populates="run")


class DataQualityIssue(Base):
    __tablename__ = "data_quality_issues"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ingestion_run_id: Mapped[int] = mapped_column(ForeignKey("ingestion_runs.id"), index=True)
    code: Mapped[str] = mapped_column(String(60), index=True)
    doc_ref: Mapped[str | None] = mapped_column(String(10))
    severity: Mapped[Severity] = mapped_column(enum_type(Severity))
    sheet: Mapped[str | None] = mapped_column(String(60))
    column: Mapped[str | None] = mapped_column(String(80))
    row_ref: Mapped[str | None] = mapped_column(String(60))
    message: Mapped[str] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSON, default=dict)

    run: Mapped[IngestionRun] = relationship(back_populates="issues")


class Distributor(Base):
    __tablename__ = "distributors"

    distributor_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(120))
    source: Mapped[str] = mapped_column(String(40), default="derived_from_retailer_master")


class Retailer(Base):
    __tablename__ = "retailers"

    retailer_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(80), index=True)
    state: Mapped[str] = mapped_column(String(80))
    preferred_language: Mapped[str] = mapped_column(String(40))
    outlet_type: Mapped[str] = mapped_column(String(40))
    segment: Mapped[str] = mapped_column(String(40), index=True)
    distributor_id: Mapped[str] = mapped_column(ForeignKey("distributors.distributor_id"), index=True)
    contact_token: Mapped[str] = mapped_column(String(40), unique=True)
    est_monthly_sales_inr: Mapped[Decimal] = mapped_column(Money)
    ingestion_run_id: Mapped[int] = mapped_column(ForeignKey("ingestion_runs.id"))
    source_row: Mapped[int] = mapped_column(Integer)

    distributor: Mapped[Distributor] = relationship()
    preferences: Mapped[RetailerPreference] = relationship(back_populates="retailer", uselist=False)
    preferred_brands: Mapped[list[RetailerPreferredBrand]] = relationship(
        order_by="RetailerPreferredBrand.position"
    )


class RetailerPreference(Base):
    __tablename__ = "retailer_preferences"

    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), primary_key=True)
    calling_window_text: Mapped[str] = mapped_column(String(20))
    window_start: Mapped[time] = mapped_column(Time)
    window_end: Mapped[time] = mapped_column(Time)
    preferred_language: Mapped[str] = mapped_column(String(40))
    preferred_brands_text: Mapped[str] = mapped_column(String(200))
    purchase_frequency_days: Mapped[int] = mapped_column(Integer)
    typical_order_value_inr: Mapped[Decimal] = mapped_column(Money)
    cross_sell_label: Mapped[str] = mapped_column(String(120))
    dnc_source_flag: Mapped[bool] = mapped_column(Boolean)
    source_row: Mapped[int] = mapped_column(Integer)

    retailer: Mapped[Retailer] = relationship(back_populates="preferences")


class RetailerPreferredBrand(Base):
    __tablename__ = "retailer_preferred_brands"

    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), primary_key=True)
    brand: Mapped[str] = mapped_column(String(60), primary_key=True)
    position: Mapped[int] = mapped_column(Integer)


class Product(Base):
    __tablename__ = "products"

    sku_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    brand: Mapped[str] = mapped_column(String(60), index=True)
    product_name: Mapped[str] = mapped_column(String(200))
    pack_size_text: Mapped[str] = mapped_column(String(40))
    pack_qty_text: Mapped[str] = mapped_column(String(20))  # e.g. "500", "1", "5"
    pack_uom: Mapped[str] = mapped_column(String(10))  # ml | litre | g | kg (as written)
    pack_base_qty: Mapped[int] = mapped_column(Integer)  # in base unit
    pack_base_uom: Mapped[str] = mapped_column(String(4))  # ml | g
    category: Mapped[str] = mapped_column(String(60), index=True)
    mrp_inr: Mapped[Decimal] = mapped_column(Money)
    billing_price_inr: Mapped[Decimal] = mapped_column(Money)
    selling_unit: Mapped[str] = mapped_column(String(40))
    moq_units: Mapped[int] = mapped_column(Integer)
    source_row: Mapped[int] = mapped_column(Integer)


class ProductAlias(Base):
    __tablename__ = "product_aliases"
    __table_args__ = (UniqueConstraint("alias", "sku_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    alias: Mapped[str] = mapped_column(String(120), index=True)
    sku_id: Mapped[str] = mapped_column(ForeignKey("products.sku_id"))
    source: Mapped[str] = mapped_column(String(20), default="curated")


class PurchaseHistorySnapshot(Base):
    __tablename__ = "purchase_history_snapshot"
    __table_args__ = (UniqueConstraint("retailer_id", "sku_id"),)

    transaction_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    retailer_id: Mapped[str] = mapped_column(ForeignKey("retailers.retailer_id"), index=True)
    sku_id: Mapped[str] = mapped_column(ForeignKey("products.sku_id"), index=True)
    order_date: Mapped[date] = mapped_column(Date)
    last_qty: Mapped[int] = mapped_column(Integer)
    prev_qty: Mapped[int] = mapped_column(Integer)
    avg_monthly_qty: Mapped[int] = mapped_column(Integer)
    days_since_source: Mapped[int] = mapped_column(Integer)
    ingestion_run_id: Mapped[int] = mapped_column(ForeignKey("ingestion_runs.id"))
    source_row: Mapped[int] = mapped_column(Integer)

    product: Mapped[Product] = relationship()


class InventorySnapshot(Base):
    __tablename__ = "inventory_snapshots"
    __table_args__ = (UniqueConstraint("distributor_id", "sku_id", "snapshot_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    distributor_id: Mapped[str] = mapped_column(ForeignKey("distributors.distributor_id"), index=True)
    sku_id: Mapped[str] = mapped_column(ForeignKey("products.sku_id"), index=True)
    snapshot_date: Mapped[date] = mapped_column(Date)
    available_units: Mapped[int] = mapped_column(Integer)
    status_source: Mapped[str] = mapped_column(String(30))
    status_derived: Mapped[str] = mapped_column(String(30))
    ingestion_run_id: Mapped[int] = mapped_column(ForeignKey("ingestion_runs.id"))
    source_row: Mapped[int] = mapped_column(Integer)


class CallScenario(Base):
    __tablename__ = "call_scenarios"

    scenario_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    setup: Mapped[str] = mapped_column(Text)
    expected_behaviour: Mapped[str] = mapped_column(Text)
    pass_criteria: Mapped[str] = mapped_column(Text)
    source_row: Mapped[int] = mapped_column(Integer)
