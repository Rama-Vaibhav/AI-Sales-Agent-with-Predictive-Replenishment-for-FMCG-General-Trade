"""Order drafts and confirmed orders. Shares the exact services the agent's tools use."""
from __future__ import annotations

import hashlib
import json

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_cfg, get_clock_state, get_db
from app.api.schemas import (
    CancelIn,
    ConfirmIn,
    DraftCreateIn,
    DraftItemIn,
    DraftItemOut,
    DraftItemPatchIn,
    DraftOut,
)
from app.config import IntelligenceConfig
from app.core.clock import ClockState
from app.core.errors import ConflictError, NotFoundError, StateConflict, ValidationFailed
from app.db.models import CallSession, ConversationMessage, IdempotencyKey, Order, OrderDraft, Product, PurchaseEvent
from app.domain.enums import Actor, OrderStatus
from app.services import orders as svc
from app.services.quantity import normalise_quantity

router = APIRouter(tags=["orders"])


def draft_out(db: Session, d: OrderDraft) -> DraftOut:
    items = []
    for i in d.items:
        p = db.get(Product, i.sku_id)
        items.append(DraftItemOut(id=i.id, sku_id=i.sku_id, product=svc.label(p), quantity_units=i.quantity_units,
                                  original_expression=i.original_expression, unit_interpretation=i.unit_interpretation,
                                  unit_price_inr=i.unit_price_inr, line_total_inr=i.line_total_inr,
                                  inventory_check=i.inventory_check, source=i.source))
    return DraftOut(id=d.id, call_id=d.call_id, retailer_id=d.retailer_id, distributor_id=d.distributor_id,
                    status=d.status.value, version=d.version, last_summary_version=d.last_summary_version,
                    total_inr=sum((i.line_total_inr for i in d.items), svc.Decimal("0.00")), items=items,
                    created_at=d.created_at, updated_at=d.updated_at)


def _quantity(db: Session, retailer_id: str, sku_id: str, units: int | None, expression: str | None) -> tuple[int, str | None, str | None]:
    if units is not None:
        return units, expression or str(units), None
    if not expression:
        raise ValidationFailed("Give quantity_units or quantity_expression")
    p = db.get(Product, sku_id)
    if p is None:
        raise NotFoundError(f"Product {sku_id} not found")
    last = db.scalars(select(PurchaseEvent.quantity_units).where(
        PurchaseEvent.retailer_id == retailer_id, PurchaseEvent.sku_id == sku_id)
        .order_by(PurchaseEvent.event_date.desc(), PurchaseEvent.id.desc())).first()
    q = normalise_quantity(expression, selling_unit=p.selling_unit, pack_base_qty=p.pack_base_qty,
                           pack_base_uom=p.pack_base_uom, pack_label=svc.label(p), last_qty=last)
    if not q.usable:
        raise ValidationFailed(q.question or "Quantity needs clarification", details=q.as_dict())
    return q.units, expression, q.interpretation


def _check_call(db: Session, call_id: str | None, retailer_id: str) -> None:
    if call_id is None:
        return
    call = db.get(CallSession, call_id)
    if call is None or call.retailer_id != retailer_id:
        raise ValidationFailed("call_id does not belong to this retailer")
    if call.ended_at is not None:
        raise StateConflict("The call has ended")


@router.get("/orders")
def list_orders(status: OrderStatus | None = None, retailer_id: str | None = None, call_id: str | None = None,
                db: Session = Depends(get_db)):
    stmt = select(Order).options(selectinload(Order.items)).order_by(Order.confirmed_at.desc())
    if status:
        stmt = stmt.where(Order.status == status)
    if retailer_id:
        stmt = stmt.where(Order.retailer_id == retailer_id)
    if call_id:
        stmt = stmt.where(Order.call_id == call_id)
    return [svc.order_record(db, o) for o in db.scalars(stmt)]


@router.get("/orders/drafts", response_model=list[DraftOut])
def list_drafts(status: str | None = None, retailer_id: str | None = None, db: Session = Depends(get_db)):
    stmt = select(OrderDraft).options(selectinload(OrderDraft.items)).order_by(OrderDraft.id.desc())
    if status:
        stmt = stmt.where(OrderDraft.status == status.upper())
    if retailer_id:
        stmt = stmt.where(OrderDraft.retailer_id == retailer_id)
    return [draft_out(db, d) for d in db.scalars(stmt.limit(500))]


@router.get("/orders/drafts/{draft_id}", response_model=DraftOut)
def get_draft(draft_id: int, db: Session = Depends(get_db)):
    return draft_out(db, svc.get_draft(db, draft_id))


@router.post("/orders/draft", response_model=DraftOut, status_code=201)
def create_draft(body: DraftCreateIn, db: Session = Depends(get_db)):
    _check_call(db, body.call_id, body.retailer_id)
    d = svc.create_draft(db, retailer_id=body.retailer_id, call_id=body.call_id, actor=Actor.OPERATOR)
    db.commit()
    return draft_out(db, svc.get_draft(db, d.id))


@router.post("/orders/{draft_id}/items", response_model=DraftOut)
def add_item(draft_id: int, body: DraftItemIn, db: Session = Depends(get_db),
             clock: ClockState = Depends(get_clock_state), cfg: IntelligenceConfig = Depends(get_cfg)):
    d = svc.get_draft(db, draft_id)
    units, expr, interp = _quantity(db, d.retailer_id, body.sku_id, body.quantity_units, body.quantity_expression)
    svc.add_item(db, clock, cfg, d, sku_id=body.sku_id, qty=units, original_expression=expr, interpretation=interp,
                 source="OPERATOR", actor=Actor.OPERATOR)
    db.commit()
    return draft_out(db, svc.get_draft(db, draft_id))


@router.patch("/orders/{draft_id}/items/{item_id}", response_model=DraftOut)
def patch_item(draft_id: int, item_id: int, body: DraftItemPatchIn, db: Session = Depends(get_db),
               clock: ClockState = Depends(get_clock_state), cfg: IntelligenceConfig = Depends(get_cfg)):
    d = svc.get_draft(db, draft_id)
    item = next((i for i in d.items if i.id == item_id), None)
    if item is None:
        raise NotFoundError(f"Item {item_id} not in draft {draft_id}")
    units, expr, interp = _quantity(db, d.retailer_id, item.sku_id, body.quantity_units, body.quantity_expression)
    svc.update_item(db, clock, cfg, d, item_id=item_id, qty=units, original_expression=expr, interpretation=interp,
                    actor=Actor.OPERATOR)
    db.commit()
    return draft_out(db, svc.get_draft(db, draft_id))


@router.delete("/orders/{draft_id}/items/{item_id}", response_model=DraftOut)
def delete_item(draft_id: int, item_id: int, db: Session = Depends(get_db)):
    d = svc.get_draft(db, draft_id)
    svc.remove_item(db, d, item_id=item_id, actor=Actor.OPERATOR)
    db.commit()
    return draft_out(db, svc.get_draft(db, draft_id))


@router.get("/orders/{draft_id}/summary")
def get_summary(draft_id: int, db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state),
                cfg: IntelligenceConfig = Depends(get_cfg)):
    """Read-only preview of the canonical read-back (does not change the draft state)."""
    return svc.build_summary(db, clock, cfg, svc.get_draft(db, draft_id), mark_awaiting=False)


@router.post("/orders/{draft_id}/review")
def review(draft_id: int, db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state),
           cfg: IntelligenceConfig = Depends(get_cfg)):
    """Validate and produce the read-back for the current version; the draft then awaits confirmation."""
    out = svc.build_summary(db, clock, cfg, svc.get_draft(db, draft_id), actor=Actor.OPERATOR)
    db.commit()
    return out


@router.post("/orders/{draft_id}/validate")
def validate(draft_id: int, db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state),
             cfg: IntelligenceConfig = Depends(get_cfg)):
    v = svc.validate_draft(db, clock, cfg, svc.get_draft(db, draft_id))
    return {"ok": v.ok, "issues": v.issues, "inventory_basis": v.inventory_basis.value, "disclosures": v.disclosures}


@router.post("/orders/{draft_id}/confirm")
def confirm(draft_id: int, body: ConfirmIn, request: Request, db: Session = Depends(get_db),
            clock: ClockState = Depends(get_clock_state), cfg: IntelligenceConfig = Depends(get_cfg),
            idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    if not idempotency_key or len(idempotency_key) > 80:
        raise ValidationFailed("An Idempotency-Key header (max 80 chars) is required")
    req_hash = hashlib.sha256(json.dumps({"draft": draft_id, **body.model_dump()}, sort_keys=True,
                                         default=str).encode()).hexdigest()
    prior = db.get(IdempotencyKey, idempotency_key)
    if prior is not None:
        if prior.request_hash != req_hash:
            raise ConflictError("Idempotency-Key reused with a different request")
        return prior.response
    d = svc.get_draft(db, draft_id)
    kwargs: dict = {}
    if d.call_id:
        if body.confirmation_message_id is None:
            raise ValidationFailed("A call draft is confirmed only with the retailer's confirming message from that call")
        msg = db.get(ConversationMessage, body.confirmation_message_id)
        latest = db.scalars(select(ConversationMessage).where(
            ConversationMessage.call_id == d.call_id, ConversationMessage.role == "retailer")
            .order_by(ConversationMessage.seq.desc())).first()
        if msg is None or msg.call_id != d.call_id or msg.role != "retailer" or latest is None or latest.id != msg.id:
            raise ValidationFailed("The confirming message must be the retailer's latest message in this call")
        kwargs = dict(confirmed_by="retailer_on_call", retailer_message=msg.text,
                      affirmation_quote=body.affirmation_quote or msg.text, confirmation_message_id=msg.id)
    else:
        kwargs = dict(confirmed_by="operator", operator_note=body.operator_note)
    result = svc.confirm_order(request.app.state.engine, clock, cfg, draft_id=draft_id,
                               summary_version=body.summary_version, **kwargs)
    with request.app.state.session_factory() as s:
        out = {"created": result.created, "order": svc.order_record(s, s.get(Order, result.order.order_id)),
               "intelligence_refresh_error": result.refresh_error}
        s.add(IdempotencyKey(key=idempotency_key, endpoint=f"/orders/{draft_id}/confirm", request_hash=req_hash,
                             response=json.loads(json.dumps(out, default=str))))
        s.commit()
    return out


@router.post("/orders/{order_id}/cancel")
def cancel(order_id: str, body: CancelIn, request: Request, db: Session = Depends(get_db),
           clock: ClockState = Depends(get_clock_state), cfg: IntelligenceConfig = Depends(get_cfg)):
    if not body.reason.strip():
        raise ValidationFailed("A cancellation reason is required")
    o = svc.cancel_order(request.app.state.engine, clock, cfg, order_id=order_id, reason=body.reason)
    db.rollback()  # end this request's read snapshot so the committed cancellation is visible
    return svc.order_record(db, db.scalars(select(Order).where(Order.order_id == o.order_id)
                                          .options(selectinload(Order.items))).one())


@router.get("/orders/{order_id}")
def get_order(order_id: str, db: Session = Depends(get_db)):
    o = db.scalars(select(Order).where(Order.order_id == order_id).options(selectinload(Order.items))).first()
    if o is None:
        raise NotFoundError(f"Order {order_id} not found")
    return svc.order_record(db, o)
