"""Test-harness reset: wipe one retailer's prototype activity so the same shop can be called again.

Contact limits allow one connected call per retailer per day, which blocks repeated live tests. This removes
everything the prototype recorded for the retailer: calls (messages, state transitions), order drafts, orders
(with their stock-ledger rows and purchase events, so the learning loop is undone too), callbacks, complaints,
escalations, market insights, suggestion feedback, preference-update requests and non-workbook do-not-call entries.
Workbook data is never touched. The audit log is append-only and keeps everything, including this reset.
"""
from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.db.models import (
    CallbackTask,
    CallSession,
    CallStateTransition,
    Complaint,
    ConversationMessage,
    DncRegistry,
    Escalation,
    IdempotencyKey,
    InventoryLedger,
    MarketInsight,
    Order,
    OrderDraft,
    OrderDraftItem,
    OrderItem,
    PurchaseEvent,
    RecommendationFeedback,
    RetailerPreferenceUpdate,
)
from app.domain.enums import Actor, DncSource


def reset_retailer_activity(s: Session, retailer_id: str) -> dict:
    """Delete the retailer's prototype activity in foreign-key order. The caller commits and refreshes intelligence."""
    call_ids = list(s.scalars(select(CallSession.call_id).where(CallSession.retailer_id == retailer_id)))
    orders = list(s.execute(select(Order.order_id, Order.idempotency_key).where(Order.retailer_id == retailer_id)))
    order_ids = [o for o, _ in orders]
    draft_ids = list(s.scalars(select(OrderDraft.id).where(OrderDraft.retailer_id == retailer_id)))
    counts: dict[str, int] = {}

    def run(name: str, stmt) -> None:
        counts[name] = s.execute(stmt).rowcount or 0

    if order_ids:
        run("purchase_events", delete(PurchaseEvent).where(PurchaseEvent.order_id.in_(order_ids)))
        run("inventory_ledger", delete(InventoryLedger).where(InventoryLedger.order_id.in_(order_ids)))
        run("idempotency_keys", delete(IdempotencyKey).where(IdempotencyKey.key.in_([k for _, k in orders])))
        run("order_items", delete(OrderItem).where(OrderItem.order_id.in_(order_ids)))
        run("orders", delete(Order).where(Order.order_id.in_(order_ids)))
    if draft_ids:
        run("order_draft_items", delete(OrderDraftItem).where(OrderDraftItem.draft_id.in_(draft_ids)))
        run("order_drafts", delete(OrderDraft).where(OrderDraft.id.in_(draft_ids)))
    for name, model in (("callbacks", CallbackTask), ("complaints", Complaint), ("escalations", Escalation),
                        ("market_insights", MarketInsight), ("suggestion_feedback", RecommendationFeedback),
                        ("preference_updates", RetailerPreferenceUpdate)):
        run(name, delete(model).where(model.retailer_id == retailer_id))
    run("dnc_entries", delete(DncRegistry).where(DncRegistry.retailer_id == retailer_id,
                                                 DncRegistry.source != DncSource.WORKBOOK))
    if call_ids:
        run("state_transitions", delete(CallStateTransition).where(CallStateTransition.call_id.in_(call_ids)))
        run("messages", delete(ConversationMessage).where(ConversationMessage.call_id.in_(call_ids)))
        run("calls", delete(CallSession).where(CallSession.call_id.in_(call_ids)))
    counts = {k: v for k, v in counts.items() if v}
    audit(s, actor=Actor.OPERATOR, action="DEMO_RESET", entity_type="retailer", entity_id=retailer_id,
          payload={"deleted": counts})
    return counts
