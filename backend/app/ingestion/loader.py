"""Load a validated workbook into the database in one transaction.

Idempotent by file hash: ingesting the same file again is a no-op. If the validator reports any
ERROR, the run is recorded as FAILED (with its issues) and no reference data is loaded.
Loading into a database that already holds reference data from a different file is refused:
reset the database first (`python -m app.cli init-db --reset`).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import IntelligenceConfig, Settings
from app.core.audit import audit
from app.core.clock import active_ingestion_run
from app.core.errors import ConflictError, ValidationFailed
from app.db.models import (
    CallScenario,
    DataQualityIssue,
    Distributor,
    DncRegistry,
    IngestionRun,
    InventorySnapshot,
    Product,
    PurchaseEvent,
    PurchaseHistorySnapshot,
    Retailer,
    RetailerPreference,
    RetailerPreferredBrand,
)
from app.db.types import utcnow
from app.domain.enums import Actor, DncSource, IngestionStatus, PurchaseEventSource, Severity
from app.ingestion.reader import read_workbook
from app.ingestion.validate import ValidationResult, validate_workbook


@dataclass
class IngestionSummary:
    run_id: int | None
    status: str
    skipped: bool
    message: str
    snapshot_date: date | None = None
    row_counts: dict = field(default_factory=dict)
    issue_counts: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "run_id": self.run_id, "status": self.status, "skipped": self.skipped, "message": self.message,
            "snapshot_date": self.snapshot_date.isoformat() if self.snapshot_date else None,
            "row_counts": self.row_counts, "issue_counts": self.issue_counts,
        }


def _issue_counts(result: ValidationResult) -> dict:
    return {s.value: sum(1 for i in result.issues if i.severity == s) for s in Severity}


def ingest_workbook(session_factory: sessionmaker[Session], settings: Settings, cfg: IntelligenceConfig,
                    *, real_today: date | None = None, actor: Actor = Actor.SYSTEM) -> IngestionSummary:
    path = settings.workbook_file
    raw = read_workbook(path)
    today = real_today or datetime.now(ZoneInfo(settings.app_timezone)).date()

    with session_factory() as session:
        active = active_ingestion_run(session)
        if active is not None and active.file_sha256 == raw.sha256:
            return IngestionSummary(active.id, active.status.value, True,
                                    "This workbook (same SHA-256) is already ingested; nothing to do.",
                                    active.snapshot_date, active.row_counts)
        if session.scalar(select(func.count()).select_from(Retailer)):
            raise ConflictError(
                "The database already holds reference data from another workbook version. Reset it first: "
                "`uv run python -m app.cli init-db --reset`",
                details={"active_run_id": active.id if active else None})

    result = validate_workbook(raw, real_today=today,
                               max_inventory_age_days=int(cfg.require("inventory.max_age_days")),
                               low_stock_max=int(cfg.require("inventory.low_stock_max_units")))

    with session_factory() as session, session.begin():
        run = IngestionRun(source_file=str(path), file_sha256=raw.sha256, started_at=utcnow(),
                           status=IngestionStatus.FAILED if result.has_errors else IngestionStatus.SUCCESS,
                           is_active=False, snapshot_date=result.snapshot_date,
                           inventory_snapshot_date=result.inventory_snapshot_date,
                           row_counts=result.row_counts,
                           error_count=_issue_counts(result)["ERROR"],
                           warning_count=_issue_counts(result)["WARN"],
                           info_count=_issue_counts(result)["INFO"])
        session.add(run)
        session.flush()
        session.add_all(DataQualityIssue(ingestion_run_id=run.id, code=i.code, doc_ref=i.doc_ref,
                                         severity=i.severity, sheet=i.sheet, column=i.column,
                                         row_ref=i.row_ref, message=i.message, details=i.details)
                        for i in result.issues)
        if result.has_errors:
            run.finished_at = utcnow()
            audit(session, actor=actor, action="INGESTION_FAILED", entity_type="ingestion_run",
                  entity_id=str(run.id), payload={"errors": len(result.errors)})
            run_id = run.id
        else:
            _load_reference_data(session, run, result)
            run.is_active = True
            run.finished_at = utcnow()
            audit(session, actor=actor, action="INGESTION_COMPLETED", entity_type="ingestion_run",
                  entity_id=str(run.id), payload={"row_counts": result.row_counts,
                                                  "snapshot_date": str(result.snapshot_date)})
            run_id = run.id

    if result.has_errors:
        raise ValidationFailed(
            f"Workbook validation failed with {len(result.errors)} error(s); nothing was loaded. "
            "See GET /api/system/data-quality for details.",
            details={"run_id": run_id, "errors": [f"{i.code}: {i.message} ({i.sheet} {i.row_ref or ''})".strip()
                                                  for i in result.errors[:20]]})
    return IngestionSummary(run_id, IngestionStatus.SUCCESS.value, False, "Workbook ingested.",
                            result.snapshot_date, result.row_counts, _issue_counts(result))


def _load_reference_data(session: Session, run: IngestionRun, result: ValidationResult) -> None:
    pz = result.parsed
    dist_ids = sorted({r["distributor_id"] for r in pz.retailers} | {r["distributor_id"] for r in pz.inventory})
    session.add_all(Distributor(distributor_id=d, display_name=f"Distributor {d} (synthetic)") for d in dist_ids)
    session.add_all(
        Product(sku_id=p["sku_id"], brand=p["brand"], product_name=p["product_name"],
                pack_size_text=p["pack_size_text"], pack_qty_text=p["pack"]["qty_text"], pack_uom=p["pack"]["uom"],
                pack_base_qty=p["pack"]["base_qty"], pack_base_uom=p["pack"]["base_uom"], category=p["category"],
                mrp_inr=p["mrp_inr"], billing_price_inr=p["billing_price_inr"], selling_unit=p["selling_unit"],
                moq_units=p["moq_units"], source_row=p["_row"])
        for p in pz.products)
    session.flush()
    session.add_all(
        Retailer(retailer_id=r["retailer_id"], name=r["name"], city=r["city"], state=r["state"],
                 preferred_language=r["preferred_language"], outlet_type=r["outlet_type"], segment=r["segment"],
                 distributor_id=r["distributor_id"], contact_token=r["contact_token"],
                 est_monthly_sales_inr=r["est_monthly_sales_inr"], ingestion_run_id=run.id, source_row=r["_row"])
        for r in pz.retailers)
    session.flush()
    for p in pz.preferences:
        start, end = p["window"]
        session.add(RetailerPreference(
            retailer_id=p["retailer_id"], calling_window_text=p["calling_window_text"], window_start=start,
            window_end=end, preferred_language=p["preferred_language"],
            preferred_brands_text=p["preferred_brands_text"], purchase_frequency_days=p["purchase_frequency_days"],
            typical_order_value_inr=p["typical_order_value_inr"], cross_sell_label=p["cross_sell_label"],
            dnc_source_flag=p["dnc"], source_row=p["_row"]))
        session.add_all(RetailerPreferredBrand(retailer_id=p["retailer_id"], brand=b, position=i)
                        for i, b in enumerate(p["brands"]))
        if p["dnc"]:
            session.add(DncRegistry(retailer_id=p["retailer_id"], is_dnc=True, source=DncSource.WORKBOOK,
                                    reason="Do_Not_Call_Flag = Yes in Retailer_Preferences"))
    session.add_all(
        PurchaseHistorySnapshot(transaction_id=h["transaction_id"], retailer_id=h["retailer_id"], sku_id=h["sku_id"],
                                order_date=h["order_date"], last_qty=h["last_qty"], prev_qty=h["prev_qty"],
                                avg_monthly_qty=h["avg_monthly_qty"], days_since_source=h["days_since_source"],
                                ingestion_run_id=run.id, source_row=h["_row"])
        for h in pz.history)
    # The one dated purchase per pair becomes a fact the prediction engine reads.
    # Previous_Order_Quantity_Units is undated and is deliberately NOT turned into an event.
    session.add_all(
        PurchaseEvent(retailer_id=h["retailer_id"], sku_id=h["sku_id"], event_date=h["order_date"],
                      quantity_units=h["last_qty"], source=PurchaseEventSource.WORKBOOK_LAST_ORDER,
                      source_ref=h["transaction_id"])
        for h in pz.history)
    session.add_all(
        InventorySnapshot(distributor_id=i["distributor_id"], sku_id=i["sku_id"], snapshot_date=i["snapshot_date"],
                          available_units=i["available_units"], status_source=i["status_source"],
                          status_derived=i["status_derived"], ingestion_run_id=run.id, source_row=i["_row"])
        for i in pz.inventory)
    session.add_all(
        CallScenario(scenario_id=s["scenario_id"], name=s["name"], setup=s["setup"],
                     expected_behaviour=s["expected_behaviour"], pass_criteria=s["pass_criteria"],
                     source_row=s["_row"])
        for s in pz.scenarios)
    session.flush()
