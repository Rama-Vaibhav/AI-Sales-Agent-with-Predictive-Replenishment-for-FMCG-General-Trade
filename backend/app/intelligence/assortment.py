"""Cross-sell, trade-up and assortment-gap candidates (docs/03 §3.8). Pure functions.

The workbook's Cross_Sell_Opportunity labels are hints: each is validated against the retailer's own
purchase history and the mapped distributor's stock before anything is suggested. An assortment gap is
phrased as a question ("Do you keep Nihar?"), never as a claim about the retailer's shelf.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from fractions import Fraction

from app.domain.cross_sell_labels import LABEL_RULES, ProductLike, resolve_skus
from app.domain.enums import OpportunityKind, StockStatus
from app.intelligence.replenishment import round_half_up


@dataclass(frozen=True)
class StockInfo:
    atp_units: int
    stock_status: str


@dataclass(frozen=True)
class PeerStats:
    """Peer adoption and order sizes per SKU: by segment and across all retailers."""

    segment_size: dict[str, int]
    adopters: dict[tuple[str, str], int]  # (segment, sku) -> retailers in segment who buy it
    last_qty: dict[tuple[str, str], list[int]]  # (segment, sku) -> last order quantities
    all_last_qty: dict[str, list[int]]  # sku -> last order quantities, all retailers

    def adoption(self, segment: str, sku: str) -> float:
        size = self.segment_size.get(segment, 0)
        return self.adopters.get((segment, sku), 0) / size if size else 0.0

    def trial_qty(self, segment: str, sku: str, moq: int) -> tuple[int, str]:
        seg = self.last_qty.get((segment, sku), [])
        if seg:
            med = Fraction(statistics.median(seg)).limit_denominator(2)
            return max(round_half_up(med), moq), (f"median last order of {segment}-segment peers "
                                                  f"({float(med):g}, rounded half-up; {len(seg)} peers)")
        allq = self.all_last_qty.get(sku, [])
        if allq:
            med = Fraction(statistics.median(allq)).limit_denominator(2)
            return max(round_half_up(med), moq), (f"median last order of all retailers ({float(med):g}); "
                                                  f"no {segment}-segment peer buys it")
        return moq, "no retailer buys it yet: minimum order quantity"


@dataclass
class AssortmentCandidate:
    sku_id: str
    kind: OpportunityKind
    source_label: str | None
    rationale: str
    trial_qty: int
    trial_qty_basis: str
    atp_units: int
    stock_status: str
    preferred_brand: bool
    peer_adoption: float
    rank: int = 0
    talking_point: str = ""
    rank_key: tuple = field(default=(), repr=False)


def _label_candidates(label: str, bought: set[str], products: list[ProductLike]) -> list[tuple[str, OpportunityKind, str]]:
    rule = LABEL_RULES.get(label)
    if rule is None or rule["kind"] == "NONE":
        return []
    kind = rule["kind"]
    if kind == "REPLENISHMENT":
        targets = resolve_skus(rule["target"], products)
        if bought & targets:
            return []  # already buys it: covered by replenishment
        by_sku = {p.sku_id: p for p in products}
        entry = min(targets, key=lambda s: (getattr(by_sku[s], "pack_base_qty", 0), s)) if targets else None
        return [(entry, OpportunityKind.CROSS_SELL,
                 f"label '{label}', but the retailer has never bought it: offered as a cross-sell (entry pack)")] if entry else []
    if kind == "TRADE_UP":
        src, dst = resolve_skus(rule["from"], products), resolve_skus(rule["to"], products)
        if bought & src and not bought & dst:
            return [(s, OpportunityKind.TRADE_UP, f"label '{label}': buys the 200 ml pack but not the 500 ml")
                    for s in sorted(dst)]
        return []
    targets = resolve_skus(rule["target"], products)
    return [(s, OpportunityKind.CROSS_SELL, f"label '{label}': not in the retailer's purchase history")
            for s in sorted(targets - bought)]


def candidates_for_retailer(*, label: str, segment: str, bought: set[str], preferred_brands: list[str],
                            products: list[ProductLike], stock: dict[str, StockInfo], peers: PeerStats,
                            declined_skus: set[str]) -> tuple[list[AssortmentCandidate], list[dict]]:
    """Validated, in-stock candidates ranked by: preferred brand, Available over Low, peer adoption.

    Returns (candidates, rejected) where `rejected` records why a hinted SKU was not offered.
    """
    by_sku = {p.sku_id: p for p in products}
    preferred = {b.lower() for b in preferred_brands}
    raw: list[tuple[str, OpportunityKind, str, str | None]] = [
        (s, k, why, label) for s, k, why in _label_candidates(label, bought, products)]
    bought_brands = {by_sku[s].brand.lower() for s in bought if s in by_sku}
    for brand in preferred_brands:
        if brand.lower() in bought_brands:
            continue
        for p in sorted((p for p in products if p.brand.lower() == brand.lower()),
                        key=lambda p: (getattr(p, "pack_base_qty", 0), p.sku_id)):
            raw.append((p.sku_id, OpportunityKind.ASSORTMENT_GAP,
                        f"{brand} is a preferred brand with no purchase rows: ask whether they stock it", None))

    seen: set[str] = set()
    out: list[AssortmentCandidate] = []
    rejected: list[dict] = []
    for sku, kind, why, src in raw:
        if sku in seen:
            continue
        seen.add(sku)
        info = stock.get(sku)
        if sku in declined_skus:
            rejected.append({"sku_id": sku, "kind": kind.value, "reason": "declined by the retailer within the cooldown"})
            continue
        if info is None or info.atp_units <= 0:
            rejected.append({"sku_id": sku, "kind": kind.value, "reason": "out of stock at the mapped distributor"})
            continue
        p = by_sku[sku]
        moq = int(getattr(p, "moq_units", 1) or 1)
        qty, basis = peers.trial_qty(segment, sku, moq)
        qty = min(qty, info.atp_units)
        is_pref = p.brand.lower() in preferred
        adoption = peers.adoption(segment, sku)
        stock_rank = 0 if info.stock_status == StockStatus.AVAILABLE.value else 1
        name = f"{p.product_name} {p.pack_size_text}"
        if kind == OpportunityKind.ASSORTMENT_GAP:
            talk = f"Do you keep {p.brand}? Our {name} is available with your distributor."
        elif kind == OpportunityKind.TRADE_UP:
            talk = f"Many shops also keep the larger {name}; would you like to try a few?"
        else:
            talk = f"Would you like to try {name}? A small trial of {qty} is a common start."
        out.append(AssortmentCandidate(
            sku_id=sku, kind=kind, source_label=src, rationale=why + (". Preferred brand." if is_pref else "."),
            trial_qty=qty, trial_qty_basis=f"peer-based trial quantity: {basis}", atp_units=info.atp_units,
            stock_status=info.stock_status, preferred_brand=is_pref, peer_adoption=round(adoption, 3),
            talking_point=talk, rank_key=(0 if is_pref else 1, stock_rank, -adoption, sku)))
    out.sort(key=lambda c: c.rank_key)
    for i, c in enumerate(out, start=1):
        c.rank = i
    return out, rejected
