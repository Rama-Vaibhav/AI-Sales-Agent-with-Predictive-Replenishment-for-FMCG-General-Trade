from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_cfg, get_clock_state, get_db
from app.api.schemas import (
    DistributorOut,
    InventoryOut,
    ProductCandidateOut,
    ProductOut,
    ProductSearchOut,
    RetailerInventoryOut,
)
from app.config import IntelligenceConfig
from app.core.clock import ClockState
from app.core.errors import NotFoundError
from app.db.models import Distributor, Product, Retailer
from app.domain.enums import StockStatus
from app.services.catalog import list_products, search_products
from app.services.inventory import get_inventory_for_retailer, list_distributor_inventory

router = APIRouter(tags=["catalogue & inventory"])


@router.get("/products", response_model=list[ProductOut])
def products(brand: str | None = None, category: str | None = None, db: Session = Depends(get_db)):
    return list_products(db, brand, category)


@router.get("/products/search", response_model=ProductSearchOut)
def products_search(q: str = Query(..., min_length=1, max_length=120), db: Session = Depends(get_db)):
    candidates, ambiguous = search_products(db, q)
    return ProductSearchOut(query=q, ambiguous=ambiguous, candidates=[
        ProductCandidateOut(product=ProductOut.model_validate(c.product), score=c.score, matched=c.matched)
        for c in candidates])


@router.get("/inventory/{retailer_id}/{sku_id}", response_model=RetailerInventoryOut)
def retailer_inventory(retailer_id: str, sku_id: str, db: Session = Depends(get_db),
                       clock: ClockState = Depends(get_clock_state), cfg: IntelligenceConfig = Depends(get_cfg)):
    view = get_inventory_for_retailer(db, clock, cfg, retailer_id, sku_id)
    return RetailerInventoryOut(**view.as_dict(), retailer_id=retailer_id,
                                product=ProductOut.model_validate(db.get(Product, sku_id)))


@router.get("/distributors", response_model=list[DistributorOut])
def distributors(db: Session = Depends(get_db), clock: ClockState = Depends(get_clock_state),
                 cfg: IntelligenceConfig = Depends(get_cfg)):
    counts = dict(db.execute(select(Retailer.distributor_id, func.count()).group_by(Retailer.distributor_id)).all())
    out = []
    for d in db.scalars(select(Distributor).order_by(Distributor.distributor_id)):
        views = list_distributor_inventory(db, clock, cfg, d.distributor_id)
        out.append(DistributorOut(
            distributor_id=d.distributor_id, display_name=d.display_name, retailer_count=counts.get(d.distributor_id, 0),
            out_of_stock_skus=sum(v.stock_status == StockStatus.OUT.value for v in views),
            low_stock_skus=sum(v.stock_status == StockStatus.LOW.value for v in views)))
    return out


@router.get("/distributors/{distributor_id}/inventory", response_model=list[InventoryOut])
def distributor_inventory(distributor_id: str, db: Session = Depends(get_db),
                          clock: ClockState = Depends(get_clock_state), cfg: IntelligenceConfig = Depends(get_cfg)):
    if db.get(Distributor, distributor_id) is None:
        raise NotFoundError(f"Distributor {distributor_id} not found")
    return [InventoryOut(**v.as_dict()) for v in list_distributor_inventory(db, clock, cfg, distributor_id)]
