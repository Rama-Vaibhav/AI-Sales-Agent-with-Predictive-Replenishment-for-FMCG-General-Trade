"""Order drafts, validation, canonical summary and transactional confirmation (docs/04 §4.6).

Rules enforced here (not in prompts):
* stock is always the retailer's mapped distributor; a line can never exceed ATP and is never reduced silently
* prices are the billing price from Product_Master (Decimal); no discount field exists anywhere
* every draft change bumps the version; a summary is valid only for the version it was produced for
* confirmation needs: AWAITING_CONFIRMATION, the summarised version, evidence (an affirmation quoted verbatim
  from the retailer's latest message and classified STRONG_AFFIRM), and a successful stock re-check inside
  one BEGIN IMMEDIATE transaction. Idempotency key = hash(call, draft, version): a repeat returns the same order.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, selectinload

from app.config import IntelligenceConfig
from app.core.audit import audit
from app.core.clock import ClockState
from app.core.errors import InsufficientStock, NotFoundError, StateConflict, ValidationFailed
from app.db.models import (
    InventoryLedger,
    Order,
    OrderDraft,
    OrderDraftItem,
    OrderItem,
    Product,
    PurchaseEvent,
    Retailer,
)
from app.db.types import utcnow
from app.domain.enums import (
    Actor,
    DraftStatus,
    InventoryBasis,
    LedgerReason,
    OrderStatus,
    PurchaseEventSource,
)
from app.services.confirmation import classify_confirmation, combine, quote_in_message
from app.services.inventory import InventoryView, get_inventory

log = logging.getLogger("app.orders")
TWO = Decimal("0.01")


def money(v: Decimal) -> str:
    return f"₹{v:,.2f}"


def label(p: Product) -> str:
    return f"{p.product_name} {p.pack_size_text}"


def unit_word(p: Product, n: int) -> str:
    u = p.selling_unit
    if n == 1:
        return u
    return u + "s" if not u.endswith("s") else u


# --------------------------------------------------------------------------- drafts
def _draft(session: Session, draft_id: int) -> OrderDraft:
    d = session.scalars(select(OrderDraft).where(OrderDraft.id == draft_id)
                        .options(selectinload(OrderDraft.items))).first()
    if d is None:
        raise NotFoundError(f"Draft {draft_id} not found")
    return d


def get_draft(session: Session, draft_id: int) -> OrderDraft:
    return _draft(session, draft_id)


def open_draft_for_call(session: Session, call_id: str) -> OrderDraft | None:
    return session.scalars(select(OrderDraft).where(
        OrderDraft.call_id == call_id, OrderDraft.status.in_([DraftStatus.OPEN, DraftStatus.AWAITING_CONFIRMATION]))
        .options(selectinload(OrderDraft.items)).order_by(OrderDraft.id.desc())).first()


def create_draft(session: Session, *, retailer_id: str, call_id: str | None, actor: Actor = Actor.AGENT) -> OrderDraft:
    retailer = session.get(Retailer, retailer_id)
    if retailer is None:
        raise NotFoundError(f"Retailer {retailer_id} not found")
    if call_id:
        existing = open_draft_for_call(session, call_id)
        if existing is not None:
            return existing
    d = OrderDraft(call_id=call_id, retailer_id=retailer_id, distributor_id=retailer.distributor_id,
                   status=DraftStatus.OPEN, version=1)
    session.add(d)
    session.flush()
    audit(session, actor=actor, action="DRAFT_CREATED", entity_type="order_draft", entity_id=str(d.id),
          call_id=call_id, payload={"retailer_id": retailer_id, "distributor_id": retailer.distributor_id})
    return d


def _editable(d: OrderDraft) -> None:
    if d.status not in (DraftStatus.OPEN, DraftStatus.AWAITING_CONFIRMATION):
        raise StateConflict(f"Draft {d.id} is {d.status.value} and cannot be changed")


def _bump(d: OrderDraft) -> None:
    """Any change invalidates a read-back: back to OPEN with a new version (G-EDIT)."""
    d.version += 1
    d.status = DraftStatus.OPEN


def _stock_policy(view: InventoryView, cfg: IntelligenceConfig) -> None:
    if view.freshness == "MISSING":
        raise InsufficientStock(f"No stock record for {view.sku_id} at {view.distributor_id}",
                                details={"sku_id": view.sku_id, "available_units": 0})
    if not view.is_fresh and not cfg.require("inventory.allow_orders_on_stale_inventory"):
        raise StateConflict("Stock data is stale and orders on stale stock are disabled",
                            details={"sku_id": view.sku_id, "disclosure": view.disclosure})


def check_line(session: Session, clock: ClockState, cfg: IntelligenceConfig, d: OrderDraft, sku_id: str,
               qty: int, *, exclude_item_id: int | None = None) -> tuple[Product, InventoryView]:
    p = session.get(Product, sku_id)
    if p is None:
        raise NotFoundError(f"Product {sku_id} not found")
    if not isinstance(qty, int) or qty <= 0:
        raise ValidationFailed("Quantity must be a whole number of at least 1")
    if qty < p.moq_units or qty % max(p.moq_units, 1):
        raise ValidationFailed(f"{label(p)} must be ordered in multiples of {p.moq_units} (MOQ)",
                               details={"sku_id": sku_id, "moq_units": p.moq_units})
    view = get_inventory(session, clock, cfg, d.distributor_id, sku_id)
    _stock_policy(view, cfg)
    if qty > view.atp_units:
        raise InsufficientStock(
            f"Only {view.atp_units} {unit_word(p, view.atp_units)} of {label(p)} available at {d.distributor_id}",
            details={"sku_id": sku_id, "requested_units": qty, "available_units": view.atp_units,
                     "disclosure": view.disclosure})
    return p, view


def add_item(session: Session, clock: ClockState, cfg: IntelligenceConfig, d: OrderDraft, *, sku_id: str, qty: int,
             original_expression: str | None = None, interpretation: str | None = None,
             source: str = "RETAILER_REQUEST", actor: Actor = Actor.AGENT) -> OrderDraftItem:
    _editable(d)
    existing = next((i for i in d.items if i.sku_id == sku_id), None)
    if existing is not None:
        return update_item(session, clock, cfg, d, item_id=existing.id, qty=qty,
                           original_expression=original_expression, interpretation=interpretation, actor=actor)
    p, view = check_line(session, clock, cfg, d, sku_id, qty)
    item = OrderDraftItem(sku_id=sku_id, quantity_units=qty, original_expression=original_expression,
                          unit_interpretation=interpretation, unit_price_inr=p.billing_price_inr,
                          line_total_inr=(p.billing_price_inr * qty).quantize(TWO), inventory_check=view.as_dict(),
                          source=source)
    d.items.append(item)
    _bump(d)
    session.flush()
    audit(session, actor=actor, action="DRAFT_ITEM_ADDED", entity_type="order_draft", entity_id=str(d.id),
          call_id=d.call_id, payload={"sku_id": sku_id, "qty": qty, "expression": original_expression,
                                      "version": d.version, "atp": view.atp_units})
    return item


def update_item(session: Session, clock: ClockState, cfg: IntelligenceConfig, d: OrderDraft, *, item_id: int | None = None,
                sku_id: str | None = None, qty: int, original_expression: str | None = None,
                interpretation: str | None = None, actor: Actor = Actor.AGENT) -> OrderDraftItem:
    _editable(d)
    item = next((i for i in d.items if (item_id is not None and i.id == item_id) or
                 (item_id is None and i.sku_id == sku_id)), None)
    if item is None:
        raise NotFoundError("That product is not in the order draft")
    p, view = check_line(session, clock, cfg, d, item.sku_id, qty)
    before = item.quantity_units
    item.quantity_units = qty
    item.line_total_inr = (item.unit_price_inr * qty).quantize(TWO)
    item.inventory_check = view.as_dict()
    if original_expression:
        item.original_expression = original_expression
    if interpretation:
        item.unit_interpretation = interpretation
    _bump(d)
    session.flush()
    audit(session, actor=actor, action="DRAFT_ITEM_UPDATED", entity_type="order_draft", entity_id=str(d.id),
          call_id=d.call_id, payload={"sku_id": item.sku_id, "from": before, "to": qty, "version": d.version})
    return item


def remove_item(session: Session, d: OrderDraft, *, item_id: int | None = None, sku_id: str | None = None,
                actor: Actor = Actor.AGENT) -> None:
    _editable(d)
    item = next((i for i in d.items if (item_id is not None and i.id == item_id) or
                 (item_id is None and i.sku_id == sku_id)), None)
    if item is None:
        raise NotFoundError("That product is not in the order draft")
    d.items.remove(item)
    _bump(d)
    session.flush()
    audit(session, actor=actor, action="DRAFT_ITEM_REMOVED", entity_type="order_draft", entity_id=str(d.id),
          call_id=d.call_id, payload={"sku_id": item.sku_id, "version": d.version})


def abandon_draft(session: Session, d: OrderDraft, *, reason: str, actor: Actor = Actor.AGENT) -> None:
    if d.status in (DraftStatus.OPEN, DraftStatus.AWAITING_CONFIRMATION):
        d.status = DraftStatus.ABANDONED
        audit(session, actor=actor, action="DRAFT_ABANDONED", entity_type="order_draft", entity_id=str(d.id),
              call_id=d.call_id, payload={"reason": reason, "version": d.version})


# --------------------------------------------------------------------------- pricing / validation / summary
def price_lines(session: Session, items: list[tuple[str, int]]) -> dict:
    lines, total = [], Decimal("0.00")
    for sku, qty in items:
        p = session.get(Product, sku)
        if p is None:
            raise NotFoundError(f"Product {sku} not found")
        lt = (p.billing_price_inr * qty).quantize(TWO)
        total += lt
        lines.append({"sku_id": sku, "product": label(p), "quantity_units": qty, "unit_price_inr": str(p.billing_price_inr),
                      "line_total_inr": str(lt), "price_basis": "billing price (no discounts)", "mrp_inr": str(p.mrp_inr)})
    return {"lines": lines, "total_inr": str(total.quantize(TWO)), "currency": "INR"}


@dataclass
class DraftValidation:
    ok: bool
    issues: list[dict] = field(default_factory=list)
    inventory_basis: InventoryBasis = InventoryBasis.FRESH
    disclosures: list[str] = field(default_factory=list)


def validate_draft(session: Session, clock: ClockState, cfg: IntelligenceConfig, d: OrderDraft) -> DraftValidation:
    issues, basis, disclosures = [], InventoryBasis.FRESH, []
    if not d.items:
        issues.append({"code": "EMPTY", "message": "The order has no lines"})
    for i in d.items:
        p = session.get(Product, i.sku_id)
        if i.unit_price_inr != p.billing_price_inr:
            issues.append({"code": "PRICE_CHANGED", "sku_id": i.sku_id, "message": f"Billing price changed for {label(p)}"})
        if i.quantity_units < p.moq_units or i.quantity_units % max(p.moq_units, 1):
            issues.append({"code": "MOQ", "sku_id": i.sku_id, "message": f"{label(p)}: MOQ {p.moq_units}"})
        view = get_inventory(session, clock, cfg, d.distributor_id, i.sku_id)
        if view.atp_units < i.quantity_units:
            issues.append({"code": "INSUFFICIENT_STOCK", "sku_id": i.sku_id, "available_units": view.atp_units,
                           "requested_units": i.quantity_units,
                           "message": f"Only {view.atp_units} of {label(p)} available"})
        if not view.is_fresh:
            basis = InventoryBasis.STALE
            if view.disclosure not in disclosures:
                disclosures.append(view.disclosure)
            if not cfg.require("inventory.allow_orders_on_stale_inventory"):
                issues.append({"code": "STALE_STOCK", "sku_id": i.sku_id, "message": view.disclosure})
    return DraftValidation(not issues, issues, basis, disclosures)


def summary_text(session: Session, d: OrderDraft, validation: DraftValidation) -> tuple[str, list[dict], Decimal]:
    lines, total = [], Decimal("0.00")
    parts = []
    for i in d.items:
        p = session.get(Product, i.sku_id)
        total += i.line_total_inr
        lines.append({"item_id": i.id, "sku_id": i.sku_id, "product": label(p), "pack": p.pack_size_text,
                      "quantity_units": i.quantity_units, "unit": unit_word(p, i.quantity_units),
                      "unit_price_inr": str(i.unit_price_inr), "line_total_inr": str(i.line_total_inr),
                      "original_expression": i.original_expression, "interpretation": i.unit_interpretation})
        parts.append(f"{i.quantity_units} {unit_word(p, i.quantity_units)} of {label(p)} at {money(i.unit_price_inr)} "
                     f"= {money(i.line_total_inr)}")
    text = "Your order: " + "; ".join(parts) + f". Total {money(total)} at billing price."
    if validation.inventory_basis == InventoryBasis.STALE:
        text += " Stock is as per the distributor's last update and will be confirmed before dispatch."
    text += " The distributor will confirm the delivery schedule. Shall I place this order?"
    return text, lines, total.quantize(TWO)


def build_summary(session: Session, clock: ClockState, cfg: IntelligenceConfig, d: OrderDraft, *,
                  mark_awaiting: bool = True, actor: Actor = Actor.AGENT) -> dict:
    """Validate, then produce the canonical read-back for the current version (G-REVIEW)."""
    v = validate_draft(session, clock, cfg, d)
    if not v.ok:
        return {"ok": False, "draft_id": d.id, "version": d.version, "issues": v.issues}
    text, lines, total = summary_text(session, d, v)
    if mark_awaiting:
        _editable(d)
        d.status = DraftStatus.AWAITING_CONFIRMATION
        d.last_summary_version = d.version
        audit(session, actor=actor, action="DRAFT_SUMMARISED", entity_type="order_draft", entity_id=str(d.id),
              call_id=d.call_id, payload={"version": d.version, "total_inr": str(total)})
    return {"ok": True, "draft_id": d.id, "version": d.version, "lines": lines, "total_inr": str(total),
            "inventory_basis": v.inventory_basis.value, "disclosures": v.disclosures, "canonical_text": text,
            "status": d.status.value}


# --------------------------------------------------------------------------- confirmation
@dataclass
class ConfirmResult:
    order: Order
    created: bool
    refresh: dict | None = None
    refresh_error: str | None = None


def idempotency_key_for(call_id: str | None, draft_id: int, version: int) -> str:
    return hashlib.sha256(f"{call_id or '-'}:{draft_id}:{version}".encode()).hexdigest()[:40]


def _new_order_id(bd: date) -> str:
    return f"ORD-{bd:%Y%m%d}-{secrets.token_hex(3).upper()}"


def confirm_order(engine: Engine, clock: ClockState, cfg: IntelligenceConfig, *, draft_id: int, summary_version: int,
                  confirmed_by: str, affirmation_quote: str | None = None, retailer_message: str | None = None,
                  confirmation_message_id: int | None = None, model_classification: str | None = None,
                  idempotency_key: str | None = None, operator_note: str | None = None,
                  refresh_intelligence: bool = True) -> ConfirmResult:
    """Confirm inside one BEGIN IMMEDIATE transaction. Raises on any failed check; never partially commits."""
    from app.intelligence.evaluation_runs import record_outcome_checks  # local import: avoids a cycle

    locked = engine.execution_options(sqlite_begin_mode="IMMEDIATE")
    with Session(bind=locked, expire_on_commit=False, autoflush=False) as s:
        d = _draft(s, draft_id)
        key = idempotency_key or idempotency_key_for(d.call_id, d.id, summary_version)
        existing = s.scalars(select(Order).where((Order.idempotency_key == key) | (Order.draft_id == d.id))
                             .options(selectinload(Order.items))).first()
        if existing is not None:  # idempotent repeat: same order, nothing written
            return ConfirmResult(existing, created=False)
        if d.status != DraftStatus.AWAITING_CONFIRMATION:
            raise StateConflict(f"Draft {d.id} is {d.status.value}: read the summary back before confirming",
                                details={"status": d.status.value})
        if summary_version != d.version or d.last_summary_version != d.version:
            raise StateConflict("The order changed after it was read back; read the new summary first",
                                details={"summary_version": summary_version, "current_version": d.version,
                                         "last_summary_version": d.last_summary_version})
        if not d.items:
            raise ValidationFailed("Cannot confirm an empty order")
        if confirmed_by == "retailer_on_call":
            if not affirmation_quote or not retailer_message or not quote_in_message(affirmation_quote, retailer_message):
                raise ValidationFailed("Confirmation evidence missing: the affirmation must be quoted from the "
                                       "retailer's latest message")
            verdict = combine(classify_confirmation(retailer_message), model_classification)
            if verdict != "STRONG_AFFIRM":
                raise ValidationFailed(f"The retailer's reply is {verdict}, not an explicit confirmation",
                                       details={"classification": verdict})
        elif confirmed_by == "operator":
            if not operator_note or not operator_note.strip():
                raise ValidationFailed("Operator confirmation needs a note describing the retailer's confirmation")
        else:
            raise ValidationFailed(f"Unknown confirmation source {confirmed_by}")

        basis = InventoryBasis.FRESH
        shortfalls = []
        for i in d.items:
            p = s.get(Product, i.sku_id)
            if i.unit_price_inr != p.billing_price_inr:
                d.status = DraftStatus.OPEN
                s.commit()
                raise StateConflict(f"The billing price of {label(p)} changed; the order must be read back again")
            view = get_inventory(s, clock, cfg, d.distributor_id, i.sku_id)
            _stock_policy(view, cfg)
            if not view.is_fresh:
                basis = InventoryBasis.STALE
            if view.atp_units < i.quantity_units:
                shortfalls.append({"sku_id": i.sku_id, "product": label(p), "requested_units": i.quantity_units,
                                   "available_units": view.atp_units})
        if shortfalls:
            d.status = DraftStatus.OPEN  # back to review; nothing is reduced silently
            audit(s, actor=Actor.SYSTEM, action="CONFIRM_REJECTED_STOCK", entity_type="order_draft",
                  entity_id=str(d.id), call_id=d.call_id, payload={"shortfalls": shortfalls})
            s.commit()
            raise InsufficientStock("Stock changed before confirmation; the order was not placed",
                                    details={"shortfalls": shortfalls})

        total = sum((i.line_total_inr for i in d.items), Decimal("0.00")).quantize(TWO)
        order = Order(order_id=_new_order_id(clock.business_date), draft_id=d.id, draft_version=d.version,
                      call_id=d.call_id, retailer_id=d.retailer_id, distributor_id=d.distributor_id,
                      status=OrderStatus.CONFIRMED, total_inr=total, item_count=len(d.items), idempotency_key=key,
                      confirmation_message_id=confirmation_message_id,
                      confirmation_quote=affirmation_quote if confirmed_by == "retailer_on_call" else operator_note,
                      confirmed_by=confirmed_by, inventory_basis=basis, business_date=clock.business_date,
                      confirmed_at=utcnow())
        s.add(order)
        s.flush()
        record_outcome_checks(s, retailer_id=d.retailer_id, order_date=clock.business_date,
                              lines=[(i.sku_id, i.quantity_units) for i in d.items])
        for i in d.items:
            s.add(OrderItem(order_id=order.order_id, sku_id=i.sku_id, quantity_units=i.quantity_units,
                            unit_price_inr=i.unit_price_inr, line_total_inr=i.line_total_inr,
                            original_expression=i.original_expression))
            s.add(InventoryLedger(distributor_id=d.distributor_id, sku_id=i.sku_id, delta_units=-i.quantity_units,
                                  reason=LedgerReason.ORDER_CONFIRMED, order_id=order.order_id))
            s.add(PurchaseEvent(retailer_id=d.retailer_id, sku_id=i.sku_id, event_date=clock.business_date,
                                quantity_units=i.quantity_units, source=PurchaseEventSource.PROTOTYPE_CONFIRMED_ORDER,
                                source_ref=order.order_id, order_id=order.order_id))
        d.status = DraftStatus.CONFIRMED
        audit(s, actor=Actor.AGENT if confirmed_by == "retailer_on_call" else Actor.OPERATOR,
              action="ORDER_CONFIRMED", entity_type="order", entity_id=order.order_id, call_id=d.call_id,
              payload={"draft_id": d.id, "version": d.version, "total_inr": str(total), "basis": basis.value,
                       "quote": order.confirmation_quote})
        s.commit()
        order = s.scalars(select(Order).where(Order.order_id == order.order_id)
                          .options(selectinload(Order.items))).one()

    result = ConfirmResult(order, created=True)
    if refresh_intelligence:  # learning loop: the new purchase changes this retailer's predictions and NBA
        from app.intelligence import manager
        from app.domain.enums import RunTrigger
        try:
            with Session(bind=engine, expire_on_commit=False) as s2:
                result.refresh = manager.refresh(s2, clock, cfg, trigger=RunTrigger.ORDER_CONFIRMED,
                                                 retailer_id=order.retailer_id)
        except Exception as exc:  # the order stands; the failure is reported, never hidden
            log.exception("Post-order intelligence refresh failed")
            result.refresh_error = f"{type(exc).__name__}: {exc}"
    return result


def cancel_order(engine: Engine, clock: ClockState, cfg: IntelligenceConfig, *, order_id: str, reason: str,
                 actor: Actor = Actor.OPERATOR) -> Order:
    locked = engine.execution_options(sqlite_begin_mode="IMMEDIATE")
    with Session(bind=locked, expire_on_commit=False, autoflush=False) as s:
        o = s.scalars(select(Order).where(Order.order_id == order_id).options(selectinload(Order.items))).first()
        if o is None:
            raise NotFoundError(f"Order {order_id} not found")
        if o.status == OrderStatus.CANCELLED:
            return o
        o.status = OrderStatus.CANCELLED
        o.cancelled_at = utcnow()
        o.cancel_reason = reason
        for i in o.items:
            s.add(InventoryLedger(distributor_id=o.distributor_id, sku_id=i.sku_id, delta_units=i.quantity_units,
                                  reason=LedgerReason.ORDER_CANCELLED, order_id=o.order_id))
        # a cancelled order is not purchase evidence: its derived purchase events are removed (audited)
        for e in s.scalars(select(PurchaseEvent).where(PurchaseEvent.order_id == o.order_id)):
            s.delete(e)
        audit(s, actor=actor, action="ORDER_CANCELLED", entity_type="order", entity_id=o.order_id,
              call_id=o.call_id, payload={"reason": reason})
        s.commit()
    from app.domain.enums import RunTrigger
    from app.intelligence import manager
    with Session(bind=engine, expire_on_commit=False) as s2:
        manager.refresh(s2, clock, cfg, trigger=RunTrigger.MANUAL, retailer_id=o.retailer_id, actor=actor)
    return o


def order_record(session: Session, o: Order) -> dict:
    """Structured order record (GET /api/orders/{id})."""
    lines = []
    for i in o.items:
        p = session.get(Product, i.sku_id)
        lines.append({"sku_id": i.sku_id, "product": label(p), "brand": p.brand, "pack": p.pack_size_text,
                      "quantity_units": i.quantity_units, "unit": unit_word(p, i.quantity_units),
                      "unit_price_inr": str(i.unit_price_inr), "line_total_inr": str(i.line_total_inr),
                      "original_expression": i.original_expression})
    r = session.get(Retailer, o.retailer_id)
    return {"order_id": o.order_id, "retailer_id": o.retailer_id, "retailer_name": r.name if r else None,
            "distributor_id": o.distributor_id, "call_id": o.call_id, "draft_id": o.draft_id,
            "draft_version": o.draft_version, "lines": lines, "item_count": o.item_count,
            "total_inr": str(o.total_inr), "currency": "INR", "price_basis": "billing price; no discounts",
            "status": o.status.value, "business_date": o.business_date.isoformat(),
            "confirmed_at": o.confirmed_at.isoformat(), "confirmed_by": o.confirmed_by,
            "confirmation_quote": o.confirmation_quote, "confirmation_message_id": o.confirmation_message_id,
            "inventory_basis": o.inventory_basis.value, "idempotency_key": o.idempotency_key,
            "cancelled_at": o.cancelled_at.isoformat() if o.cancelled_at else None, "cancel_reason": o.cancel_reason,
            "data_note": "Prototype order on synthetic data; not a real Marico order."}
