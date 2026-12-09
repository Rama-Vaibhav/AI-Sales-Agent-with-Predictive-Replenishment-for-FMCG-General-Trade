"""Ingestion into the database: counts, facts, idempotency, failure safety."""
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.config import load_intelligence_config
from app.core.errors import ConflictError, ValidationFailed
from app.db.base import Base
from app.db.models import (
    DataQualityIssue,
    DncRegistry,
    IngestionRun,
    InventorySnapshot,
    Product,
    PurchaseEvent,
    Retailer,
    RetailerPreferredBrand,
)
from app.db.session import make_engine, make_session_factory
from app.domain.enums import IngestionStatus, PurchaseEventSource
from app.ingestion.loader import ingest_workbook
from tests.conftest import header_index, make_settings


def _count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def test_reference_data_loaded_with_exact_counts(session_factory):
    with session_factory() as s:
        assert _count(s, Retailer) == 100
        assert _count(s, Product) == 20
        assert _count(s, InventorySnapshot) == 200
        assert _count(s, RetailerPreferredBrand) > 100
        run = s.scalars(select(IngestionRun).where(IngestionRun.is_active.is_(True))).one()
        assert run.status == IngestionStatus.SUCCESS and str(run.snapshot_date) == "2026-11-20"
        assert run.error_count == 0


def test_each_snapshot_row_yields_exactly_one_dated_purchase_event(session_factory):
    with session_factory() as s:
        events = s.scalars(select(PurchaseEvent)).all()
        assert len(events) == 1000
        assert {e.source for e in events} == {PurchaseEventSource.WORKBOOK_LAST_ORDER}
        e = s.scalars(select(PurchaseEvent).where(PurchaseEvent.retailer_id == "R068",
                                                  PurchaseEvent.sku_id == "P007")).one()
        assert str(e.event_date) == "2026-10-08" and e.quantity_units == 9  # last order, never the undated previous


def test_dnc_registry_seeded_from_workbook(session_factory):
    with session_factory() as s:
        ids = sorted(r.retailer_id for r in s.scalars(select(DncRegistry).where(DncRegistry.is_dnc.is_(True))))
        assert ids == ["R001", "R025", "R082"]


def test_money_is_exact_decimal_and_pack_sizes_parsed(session_factory):
    with session_factory() as s:
        p1, p7 = s.get(Product, "P001"), s.get(Product, "P007")
        assert p1.billing_price_inr == Decimal("176.00") and p1.mrp_inr == Decimal("220.00")
        assert (p7.pack_base_qty, p7.pack_base_uom, p7.selling_unit) == (5000, "ml", "5-litre pack")


def test_issues_persisted_for_the_run(session_factory):
    with session_factory() as s:
        codes = set(s.scalars(select(DataQualityIssue.code)))
        assert {"README_COUNT_MISMATCH", "HISTORY_IS_SNAPSHOT", "CROSS_SELL_LABEL_INCONSISTENT"} <= codes


def _fresh_factory(settings):
    engine = make_engine(settings.resolved_database_url)
    Base.metadata.create_all(engine)
    return make_session_factory(engine)


def test_reingesting_same_file_is_a_noop(tmp_path):
    settings = make_settings(tmp_path)
    cfg = load_intelligence_config(settings.intelligence_config_file)
    factory = _fresh_factory(settings)
    first = ingest_workbook(factory, settings, cfg)
    second = ingest_workbook(factory, settings, cfg)
    assert not first.skipped and second.skipped and second.run_id == first.run_id
    with factory() as s:
        assert _count(s, Retailer) == 100 and _count(s, IngestionRun) == 1


def test_invalid_workbook_loads_nothing_and_records_failed_run(tmp_path, mutated_workbook):
    def break_it(wb):
        ws = wb["Purchase_History"]
        ws.cell(row=2, column=header_index(ws)["Order_Date"], value="not-a-date")
    path = mutated_workbook(break_it)
    settings = make_settings(tmp_path, workbook_path=str(path))
    cfg = load_intelligence_config(settings.intelligence_config_file)
    factory = _fresh_factory(settings)
    with pytest.raises(ValidationFailed):
        ingest_workbook(factory, settings, cfg)
    with factory() as s:
        assert _count(s, Retailer) == 0 and _count(s, PurchaseEvent) == 0
        run = s.scalars(select(IngestionRun)).one()
        assert run.status == IngestionStatus.FAILED and not run.is_active and run.error_count >= 1


def test_different_workbook_over_existing_data_is_refused(tmp_path, mutated_workbook):
    settings = make_settings(tmp_path)
    cfg = load_intelligence_config(settings.intelligence_config_file)
    factory = _fresh_factory(settings)
    ingest_workbook(factory, settings, cfg)
    changed = mutated_workbook(lambda wb: wb["README"].cell(row=2, column=2, value="edited"))
    with pytest.raises(ConflictError):
        ingest_workbook(factory, make_settings(tmp_path, workbook_path=str(changed)), cfg)
