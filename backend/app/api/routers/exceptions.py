"""Exception queues: callbacks, complaints, escalations, Do-Not-Call registry, market insights, feedback.
Every change triggers a next-best-action refresh for the affected retailer."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_cfg, get_clock_state, get_db
from app.api.schemas import CallbackIn, ComplaintIn, DncClearIn, EscalationIn, StatusPatchIn
from app.config import IntelligenceConfig
from app.core.clock import ClockState
from app.db.models import (
    CallbackTask,
    Complaint,
    DncRegistry,
    Escalation,
    MarketInsight,
    RecommendationFeedback,
    Retailer,
)
from app.domain.enums import Actor, RunTrigger
from app.intelligence import manager
from app.services import exceptions as svc
from app.services.dnc import effective_dnc_map

router = APIRouter(prefix="/exceptions", tags=["exceptions"])


def _names(db: Session) -> dict[str, str]:
    return {r.retailer_id: r.name for r in db.scalars(select(Retailer))}


def _row(r, names: dict[str, str]) -> dict:
    out = {c.key: getattr(r, c.key) for c in r.__table__.columns}
    for k, v in list(out.items()):
        if hasattr(v, "value"):
            out[k] = v.value
    out["retailer_name"] = names.get(out.get("retailer_id"))
    return out


def _refresh(db: Session, clock: ClockState, cfg: IntelligenceConfig, retailer_id: str) -> None:
    manager.ensure_current(db, clock, cfg)
    manager.refresh_nba(db, clock, cfg, trigger=RunTrigger.MANUAL, retailer_id=retailer_id, actor=Actor.OPERATOR)


def _list(db: Session, model, status: str | None, retailer_id: str | None):
    stmt = select(model).order_by(model.id.desc())
    if status and hasattr(model, "status"):
        stmt = stmt.where(model.status == status.upper())
    if retailer_id:
        stmt = stmt.where(model.retailer_id == retailer_id)
    names = _names(db)
    return [_row(r, names) for r in db.scalars(stmt.limit(1000))]


@router.get("/callbacks")
def callbacks(status: str | None = None, retailer_id: str | None = None, db: Session = Depends(get_db)):
    return _list(db, CallbackTask, status, retailer_id)


@router.post("/callbacks", status_code=201)
def create_callback(body: CallbackIn, db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state),
                    cfg: IntelligenceConfig = Depends(get_cfg)):
    cb = svc.create_callback(db, clock, retailer_id=body.retailer_id, call_id=None, requested_text=body.requested_text,
                             scheduled_for=body.scheduled_for, reason=body.reason, actor=Actor.OPERATOR)
    db.commit()
    _refresh(db, clock, cfg, body.retailer_id)
    return _row(cb, _names(db))


@router.patch("/callbacks/{case_id}")
def patch_callback(case_id: int, body: StatusPatchIn, db: Session = Depends(get_db),
                   clock: ClockState = Depends(get_clock_state), cfg: IntelligenceConfig = Depends(get_cfg)):
    row = svc.set_case_status(db, CallbackTask, case_id, body.status.upper(), body.note)
    db.commit()
    _refresh(db, clock, cfg, row.retailer_id)
    return _row(row, _names(db))


@router.get("/complaints")
def complaints(status: str | None = None, retailer_id: str | None = None, db: Session = Depends(get_db)):
    return _list(db, Complaint, status, retailer_id)


@router.post("/complaints", status_code=201)
def create_complaint(body: ComplaintIn, db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state),
                     cfg: IntelligenceConfig = Depends(get_cfg)):
    c = svc.create_complaint(db, clock, retailer_id=body.retailer_id, call_id=None, category=body.category.upper(),
                             description=body.description, related_order_ref=body.related_order_ref,
                             actor=Actor.OPERATOR)
    db.commit()
    _refresh(db, clock, cfg, body.retailer_id)
    return _row(c, _names(db))


@router.patch("/complaints/{case_id}")
def patch_complaint(case_id: int, body: StatusPatchIn, db: Session = Depends(get_db),
                    clock: ClockState = Depends(get_clock_state), cfg: IntelligenceConfig = Depends(get_cfg)):
    row = svc.set_case_status(db, Complaint, case_id, body.status.upper(), body.note)
    db.commit()
    _refresh(db, clock, cfg, row.retailer_id)
    return _row(row, _names(db))


@router.get("/escalations")
def escalations(status: str | None = None, retailer_id: str | None = None, db: Session = Depends(get_db)):
    return _list(db, Escalation, status, retailer_id)


@router.post("/escalations", status_code=201)
def create_escalation(body: EscalationIn, db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state),
                      cfg: IntelligenceConfig = Depends(get_cfg)):
    e = svc.create_escalation(db, clock, retailer_id=body.retailer_id, call_id=None, reason=body.reason.upper(),
                              details=body.details, actor=Actor.OPERATOR)
    db.commit()
    _refresh(db, clock, cfg, body.retailer_id)
    return _row(e, _names(db))


@router.patch("/escalations/{case_id}")
def patch_escalation(case_id: int, body: StatusPatchIn, db: Session = Depends(get_db),
                     clock: ClockState = Depends(get_clock_state), cfg: IntelligenceConfig = Depends(get_cfg)):
    row = svc.set_case_status(db, Escalation, case_id, body.status.upper(), body.note)
    db.commit()
    _refresh(db, clock, cfg, row.retailer_id)
    return _row(row, _names(db))


@router.get("/dnc")
def dnc(db: Session = Depends(get_db)):
    names = _names(db)
    effective = effective_dnc_map(db)
    return {
        "effective": [{"retailer_id": rid, "retailer_name": names.get(rid), "is_dnc": s.is_dnc, "source": s.source,
                       "since": s.since, "reason": s.reason} for rid, s in sorted(effective.items()) if s.is_dnc],
        "registry": [_row(r, names) for r in db.scalars(select(DncRegistry).order_by(DncRegistry.id.desc()))],
        "note": "Append-only. Calls can only set Do-Not-Call; lifting it needs an operator and a documented reason.",
    }


@router.post("/dnc/{retailer_id}/clear")
def clear_dnc(retailer_id: str, body: DncClearIn, db: Session = Depends(get_db),
              clock: ClockState = Depends(get_clock_state), cfg: IntelligenceConfig = Depends(get_cfg)):
    row = svc.clear_dnc_by_operator(db, retailer_id=retailer_id, reason=body.reason)
    db.commit()
    _refresh(db, clock, cfg, retailer_id)
    return _row(row, _names(db))


@router.get("/insights")
def insights(retailer_id: str | None = None, db: Session = Depends(get_db)):
    return _list(db, MarketInsight, None, retailer_id)


@router.get("/feedback")
def feedback(retailer_id: str | None = None, db: Session = Depends(get_db)):
    return _list(db, RecommendationFeedback, None, retailer_id)
