"""Business clock modes, inventory ATP/freshness and storage-type guarantees."""
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, text

from app.config import load_intelligence_config
from app.core.clock import BusinessClock
from app.db.models import AuditLog, InventoryLedger, Order
from app.db.types import Money, UTCDateTime
from app.domain.enums import LedgerReason
from app.services.inventory import get_inventory, get_inventory_for_retailer
from tests.conftest import make_settings

IST = ZoneInfo("Asia/Kolkata")
REAL_NOW = datetime(2026, 12, 9, 12, 30, tzinfo=IST)


def _clock(app, session, **settings_overrides):
    settings = app.state.settings.model_copy(update=settings_overrides)
    return BusinessClock(settings, session, real_now=lambda: REAL_NOW)


def test_snapshot_mode_uses_workbook_date_with_real_time(ingested_app, session_factory):
    app, _ = ingested_app
    with session_factory() as s:
        st = _clock(app, s, business_clock_mode="snapshot").state()
        assert st.business_date == date(2026, 11, 20)
        assert (st.now.hour, st.now.minute) == (12, 30) and st.now.tzinfo is not None


def test_today_and_fixed_modes(ingested_app, session_factory):
    app, _ = ingested_app
    with session_factory() as s:
        assert _clock(app, s, business_clock_mode="today").state().business_date == date(2026, 12, 9)
        fixed = _clock(app, s, business_clock_mode="fixed",
                       business_clock_fixed_datetime="2026-11-20T17:15:00").state()
        assert fixed.now == datetime(2026, 11, 20, 17, 15, tzinfo=IST)


def test_operator_override_is_audited_and_clearable(client, session_factory):
    r = client.put("/api/system/clock", json={"mode": "fixed", "fixed_datetime": "2026-11-20T10:30:00"})
    assert r.status_code == 200 and r.json()["source"] == "operator_override"
    assert r.json()["now"].startswith("2026-11-20T10:30:00")
    assert client.put("/api/system/clock", json={"mode": "fixed"}).status_code == 422
    cleared = client.put("/api/system/clock", json={"mode": None}).json()
    assert cleared["source"] == "env" and cleared["mode"] == "snapshot"
    with session_factory() as s:
        assert s.scalars(select(AuditLog).where(AuditLog.action == "CLOCK_CHANGED")).first() is not None


def test_inventory_fresh_in_snapshot_mode_and_stale_in_today_mode(ingested_app, session_factory):
    app, _ = ingested_app
    cfg = app.state.intelligence_config
    with session_factory() as s:
        snap = get_inventory(s, _clock(app, s, business_clock_mode="snapshot").state(), cfg, "D007", "P007")
        assert (snap.atp_units, snap.freshness, snap.is_fresh) == (70, "FRESH", True)
        stale = get_inventory(s, _clock(app, s, business_clock_mode="today").state(), cfg, "D007", "P007")
        assert stale.freshness == "STALE" and not stale.is_fresh and stale.age_days == 19
        assert "not live stock" in stale.disclosure


def test_retailer_lookup_only_uses_mapped_distributor(ingested_app, session_factory):
    app, _ = ingested_app
    cfg = app.state.intelligence_config
    with session_factory() as s:
        st = _clock(app, s).state()
        v = get_inventory_for_retailer(s, st, cfg, "R059", "P001")  # R059 -> D006, which has 0 units
        assert v.distributor_id == "D006" and v.atp_units == 0 and v.stock_status == "Out of stock"
        # other distributors do hold P001, but that stock is never offered to R059
        assert get_inventory(s, st, cfg, "D001", "P001").atp_units == 134


def test_ledger_movements_reduce_atp_without_touching_snapshot(tmp_path):
    from app.db.base import Base
    from app.db.session import make_engine, make_session_factory
    from app.ingestion.loader import ingest_workbook
    settings = make_settings(tmp_path)
    cfg = load_intelligence_config(settings.intelligence_config_file)
    engine = make_engine(settings.resolved_database_url)
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    ingest_workbook(factory, settings, cfg)
    with factory() as s:
        s.add(InventoryLedger(distributor_id="D007", sku_id="P007", delta_units=-25, reason=LedgerReason.ORDER_CONFIRMED))
        s.commit()
        st = BusinessClock(settings, s, real_now=lambda: REAL_NOW).state()
        v = get_inventory(s, st, cfg, "D007", "P007")
        assert (v.snapshot_units, v.reserved_units, v.atp_units) == (70, 25, 45)


def test_money_type_rejects_float_and_sub_paise():
    m = Money()
    assert m.process_bind_param("176.00", None) == 17600
    with pytest.raises(TypeError):
        m.process_bind_param(176.0, None)
    with pytest.raises(ValueError):
        m.process_bind_param("1.005", None)


def test_datetime_type_rejects_naive():
    t = UTCDateTime()
    with pytest.raises(ValueError):
        t.process_bind_param(datetime(2026, 11, 20, 12), None)
    assert t.process_bind_param(datetime(2026, 11, 20, 12, tzinfo=timezone.utc), None) == datetime(2026, 11, 20, 12)


def test_sqlite_immediate_begin_mode_is_available(ingested_app):
    engine = ingested_app[0].state.engine.execution_options(sqlite_begin_mode="IMMEDIATE")
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM orders")).scalar() == 0
    assert Order.__tablename__ == "orders"
