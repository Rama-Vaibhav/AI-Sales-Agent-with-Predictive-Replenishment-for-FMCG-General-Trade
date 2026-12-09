from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.deps import get_cfg, get_clock_state, get_db, get_settings
from app.api.schemas import (
    ClockOut,
    ClockUpdateIn,
    DataQualityOut,
    HealthOut,
    IngestionRunOut,
    IssueOut,
    ProviderStatusOut,
)
from app.config import IntelligenceConfig, Settings
from app.core.clock import BusinessClock, ClockState, active_ingestion_run, set_clock
from app.db.models import DataQualityIssue, IngestionRun
from app.domain.enums import Actor, RunTrigger
from app.intelligence import manager
from app.services.catalog import sync_aliases
from app.ingestion.loader import ingest_workbook

router = APIRouter(tags=["system"])

_SEVERITY_ORDER = {"ERROR": 0, "WARN": 1, "INFO": 2}


@router.get("/health", response_model=HealthOut)
def health(request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    db.execute(text("SELECT 1"))
    run = active_ingestion_run(db)
    clock = BusinessClock(settings, db).state()
    return HealthOut(
        status="ok" if run else "degraded",
        database="ok",
        active_ingestion_run_id=run.id if run else None,
        snapshot_date=run.snapshot_date if run else None,
        clock=ClockOut(**clock.as_dict()),
        providers=ProviderStatusOut(**settings.provider_status()),
        startup_ingestion_error=getattr(request.app.state, "startup_ingestion_error", None),
        startup_intelligence_error=getattr(request.app.state, "startup_intelligence_error", None),
    )


@router.get("/system/providers", response_model=ProviderStatusOut)
def providers(settings: Settings = Depends(get_settings)):
    return ProviderStatusOut(**settings.provider_status())


@router.get("/system/clock", response_model=ClockOut)
def get_clock(clock: ClockState = Depends(get_clock_state)):
    return ClockOut(**clock.as_dict())


@router.put("/system/clock", response_model=ClockOut)
def put_clock(body: ClockUpdateIn, db: Session = Depends(get_db), settings: Settings = Depends(get_settings),
              cfg: IntelligenceConfig = Depends(get_cfg)):
    changed = set_clock(db, settings, mode=body.mode, fixed_datetime=body.fixed_datetime, actor=Actor.OPERATOR)
    db.commit()
    state = BusinessClock(settings, db).state()
    if changed and active_ingestion_run(db) is not None:  # predictions and calling windows depend on the clock
        manager.refresh(db, state, cfg, trigger=RunTrigger.CLOCK_CHANGED, actor=Actor.OPERATOR)
    return ClockOut(**state.as_dict())


@router.get("/system/ingestion-runs", response_model=list[IngestionRunOut])
def ingestion_runs(db: Session = Depends(get_db)):
    return db.scalars(select(IngestionRun).order_by(IngestionRun.id.desc())).all()


@router.get("/system/data-quality", response_model=DataQualityOut)
def data_quality(run_id: int | None = None, severity: str | None = None, db: Session = Depends(get_db)):
    run = db.get(IngestionRun, run_id) if run_id else (
        active_ingestion_run(db) or db.scalars(select(IngestionRun).order_by(IngestionRun.id.desc())).first())
    if run is None:
        return DataQualityOut(run=None, issues=[])
    stmt = select(DataQualityIssue).where(DataQualityIssue.ingestion_run_id == run.id)
    issues = list(db.scalars(stmt))
    if severity:
        issues = [i for i in issues if i.severity.value == severity.upper()]
    issues.sort(key=lambda i: (_SEVERITY_ORDER[i.severity.value], i.doc_ref or "ZZ", i.code, i.id))
    return DataQualityOut(
        run=IngestionRunOut.model_validate(run),
        issues=[IssueOut(id=i.id, code=i.code, doc_ref=i.doc_ref, severity=i.severity.value, sheet=i.sheet,
                         column=i.column, row_ref=i.row_ref, message=i.message, details=i.details) for i in issues],
    )


@router.post("/system/ingest")
def ingest(request: Request, settings: Settings = Depends(get_settings), cfg: IntelligenceConfig = Depends(get_cfg)):
    summary = ingest_workbook(request.app.state.session_factory, settings, cfg, actor=Actor.OPERATOR)
    out = summary.as_dict()
    if not summary.skipped and summary.status == "SUCCESS":
        with request.app.state.session_factory() as db:
            out["aliases"] = sync_aliases(db)
            out["intelligence"] = manager.refresh(db, BusinessClock(settings, db).state(), cfg,
                                                  trigger=RunTrigger.MANUAL, actor=Actor.OPERATOR)
    return out
