from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_clock_state, get_db
from app.api.schemas import (
    DncEntryOut,
    DncStatusOut,
    HistoryRowOut,
    PreferencesOut,
    PurchaseEventOut,
    RetailerDetailOut,
    RetailerHistoryOut,
    RetailerSummaryOut,
)
from app.core.clock import ClockState
from app.services.dnc import dnc_history, effective_dnc
from app.services.retailers import RetailerFilters, get_history, get_retailer, list_retailers

router = APIRouter(prefix="/retailers", tags=["retailers"])


@router.get("", response_model=list[RetailerSummaryOut])
def retailers(
    distributor_id: str | None = None,
    segment: str | None = None,
    city: str | None = None,
    state: str | None = None,
    language: str | None = None,
    dnc: bool | None = None,
    q: str | None = Query(None, max_length=100),
    db: Session = Depends(get_db),
):
    rows = list_retailers(db, RetailerFilters(distributor_id, segment, city, state, language, dnc, q))
    return [
        RetailerSummaryOut(retailer_id=r.retailer_id, name=r.name, city=r.city, state=r.state, segment=r.segment,
                           outlet_type=r.outlet_type, preferred_language=r.preferred_language,
                           distributor_id=r.distributor_id,
                           calling_window=r.preferences.calling_window_text if r.preferences else None,
                           dnc=status.is_dnc)
        for r, status in rows
    ]


@router.get("/{retailer_id}", response_model=RetailerDetailOut)
def retailer_detail(retailer_id: str, db: Session = Depends(get_db)):
    r = get_retailer(db, retailer_id)
    p = r.preferences
    status = effective_dnc(db, retailer_id)
    return RetailerDetailOut(
        retailer_id=r.retailer_id, name=r.name, city=r.city, state=r.state,
        preferred_language=r.preferred_language, outlet_type=r.outlet_type, segment=r.segment,
        contact_token=r.contact_token, est_monthly_sales_inr=r.est_monthly_sales_inr,
        distributor={"distributor_id": r.distributor.distributor_id, "display_name": r.distributor.display_name},
        preferences=PreferencesOut(
            calling_window=p.calling_window_text, window_start=p.window_start.strftime("%H:%M"),
            window_end=p.window_end.strftime("%H:%M"), preferred_language=p.preferred_language,
            preferred_brands=[b.brand for b in r.preferred_brands],
            purchase_frequency_days=p.purchase_frequency_days, typical_order_value_inr=p.typical_order_value_inr,
            cross_sell_label=p.cross_sell_label, dnc_flag_in_workbook=p.dnc_source_flag),
        dnc=DncStatusOut(is_dnc=status.is_dnc, source=status.source, since=status.since, reason=status.reason),
        dnc_history=[DncEntryOut(is_dnc=d.is_dnc, source=d.source.value, reason=d.reason, call_id=d.call_id,
                                 created_at=d.created_at) for d in dnc_history(db, retailer_id)],
    )


@router.get("/{retailer_id}/history", response_model=RetailerHistoryOut)
def retailer_history(retailer_id: str, db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state)):
    rows, events = get_history(db, clock, retailer_id)
    return RetailerHistoryOut(
        retailer_id=retailer_id,
        business_date=clock.business_date,
        note=("One row per SKU from the workbook snapshot. 'previous_order_qty' has no date. "
              "'events' lists dated purchases, including orders confirmed in this prototype."),
        rows=[HistoryRowOut(
            transaction_id=h.snapshot.transaction_id, sku_id=h.product.sku_id, brand=h.product.brand,
            product_name=h.product.product_name, pack_size=h.product.pack_size_text, category=h.product.category,
            selling_unit=h.product.selling_unit, billing_price_inr=h.product.billing_price_inr,
            order_date=h.snapshot.order_date, last_order_qty=h.snapshot.last_qty,
            previous_order_qty=h.snapshot.prev_qty, avg_monthly_qty=h.snapshot.avg_monthly_qty,
            days_since_last_order=h.days_since_last_order,
            days_since_last_order_source=h.snapshot.days_since_source) for h in rows],
        events=[PurchaseEventOut(id=e.id, sku_id=e.sku_id, event_date=e.event_date, quantity_units=e.quantity_units,
                                 source=e.source.value, source_ref=e.source_ref) for e in events],
    )
