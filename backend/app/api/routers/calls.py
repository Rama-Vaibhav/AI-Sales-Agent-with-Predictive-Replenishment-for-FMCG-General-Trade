"""Simulated calls: start (eligibility re-checked), converse, simulate no-answer/busy, end.

No telephony is used: every call is simulated in the browser and labelled as such in every response.
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_db
from app.conversation.orchestrator import Orchestrator
from app.core.errors import NotFoundError
from app.db.models import Order, Retailer
from app.services import orders as order_svc

router = APIRouter(tags=["calls"])


class StartCallIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    retailer_id: str
    nba_id: int | None = None
    auto_answer: bool = True


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=2000)
    stt_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    input: Literal["text", "browser_voice"] = "text"  # how the words arrived (shown on the dashboard)


class SimulateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: str


class EndIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str | None = None


def get_orchestrator(request: Request) -> Orchestrator:
    return request.app.state.orchestrator


@router.post("/calls", status_code=201)
def start_call(body: StartCallIn, orch: Orchestrator = Depends(get_orchestrator)):
    """Start a simulated call. 409 NOT_ELIGIBLE with reasons if DNC, an open complaint, a pending human
    escalation, the attempt limit or the calling window forbids it."""
    return orch.start_call(body.retailer_id, nba_id=body.nba_id, auto_answer=body.auto_answer)


@router.get("/calls")
def list_calls(retailer_id: str | None = None, state: str | None = None, limit: int = 100,
               db: Session = Depends(get_db), orch: Orchestrator = Depends(get_orchestrator)):
    return orch.list_calls(db, retailer_id=retailer_id, state=state, limit=limit)


@router.get("/calls/{call_id}")
def get_call(call_id: str, db: Session = Depends(get_db), orch: Orchestrator = Depends(get_orchestrator)):
    from app.db.models import CallSession
    call = db.get(CallSession, call_id)
    if call is None:
        raise NotFoundError(f"Call {call_id} not found")
    return orch.view(db, call)


@router.post("/calls/{call_id}/message")
def send_message(call_id: str, body: MessageIn, orch: Orchestrator = Depends(get_orchestrator)):
    """The retailer's words (typed, or text from speech recognition with its confidence)."""
    meta = {"input": "voice", "stt": "browser"} if body.input == "browser_voice" else {"input": "text"}
    return orch.handle_message(call_id, body.text, stt_confidence=body.stt_confidence, input_meta=meta)


@router.post("/calls/{call_id}/simulate-outcome")
def simulate_outcome(call_id: str, body: SimulateIn, orch: Orchestrator = Depends(get_orchestrator)):
    """For a ringing call: answered, no_answer, busy or failed (used to test attempt limits)."""
    return orch.simulate_outcome(call_id, body.outcome)


@router.post("/calls/{call_id}/end")
def end_call(call_id: str, body: EndIn | None = None, orch: Orchestrator = Depends(get_orchestrator)):
    """Operator hang-up / disconnect. Any unconfirmed draft is abandoned, never placed."""
    return orch.end_call(call_id, reason=body.reason if body else None)


@router.get("/retailers/{retailer_id}/calls")
def retailer_calls(retailer_id: str, db: Session = Depends(get_db), orch: Orchestrator = Depends(get_orchestrator)):
    if db.get(Retailer, retailer_id) is None:
        raise NotFoundError(f"Retailer {retailer_id} not found")
    return orch.list_calls(db, retailer_id=retailer_id)


@router.get("/retailers/{retailer_id}/orders")
def retailer_orders(retailer_id: str, db: Session = Depends(get_db)):
    if db.get(Retailer, retailer_id) is None:
        raise NotFoundError(f"Retailer {retailer_id} not found")
    orders = db.scalars(select(Order).where(Order.retailer_id == retailer_id).options(selectinload(Order.items))
                        .order_by(Order.confirmed_at.desc())).all()
    return [order_svc.order_record(db, o) for o in orders]
