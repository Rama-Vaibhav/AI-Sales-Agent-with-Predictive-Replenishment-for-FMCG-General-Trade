"""Interpretation of the workbook's Cross_Sell_Opportunity labels.

Labels are treated as hints: each one is checked against the retailer's purchase history
(doc 01 DQ11). Targets are resolved from Product_Master by name/pack/brand, not hard-coded IDs.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Protocol


class ProductLike(Protocol):
    sku_id: str
    brand: str
    product_name: str
    pack_size_text: str


LABEL_RULES: dict[str, dict] = {
    "Saffola Gold replenishment": {"kind": "REPLENISHMENT", "target": {"product_name": "Saffola Gold"}},
    "Parachute 200 ml to 500 ml trade-up": {
        "kind": "TRADE_UP",
        "from": {"product_name": "Parachute Coconut Oil", "pack_size": "200 ml"},
        "to": {"product_name": "Parachute Coconut Oil", "pack_size": "500 ml"},
    },
    "Saffola Oats cross-sell": {"kind": "CROSS_SELL", "target": {"brand": "Saffola", "name_contains": "Oats"}},
    "Livon / Set Wet personal care cross-sell": {
        "kind": "CROSS_SELL", "target": {"brands": ["Livon", "Set Wet"]},
    },
    "No clear opportunity": {"kind": "NONE"},
}


def _matches(p: ProductLike, spec: dict) -> bool:
    if "product_name" in spec and p.product_name.lower() != spec["product_name"].lower():
        return False
    if "pack_size" in spec and p.pack_size_text.lower().replace(" ", "") != spec["pack_size"].lower().replace(" ", ""):
        return False
    if "brand" in spec and p.brand.lower() != spec["brand"].lower():
        return False
    if "brands" in spec and p.brand.lower() not in {b.lower() for b in spec["brands"]}:
        return False
    if "name_contains" in spec and spec["name_contains"].lower() not in p.product_name.lower():
        return False
    return True


def resolve_skus(spec: dict, products: Iterable[ProductLike]) -> set[str]:
    return {p.sku_id for p in products if _matches(p, spec)}


@dataclass
class LabelCheck:
    label: str
    known: bool
    kind: str
    consistent: bool
    reasons: list[str] = field(default_factory=list)
    candidate_skus: set[str] = field(default_factory=set)


def check_label(label: str, bought_skus: set[str], products: list[ProductLike]) -> LabelCheck:
    rule = LABEL_RULES.get(label)
    if rule is None:
        return LabelCheck(label, False, "UNKNOWN", False, ["label not recognised"])
    kind = rule["kind"]
    if kind == "NONE":
        return LabelCheck(label, True, kind, True)
    if kind == "REPLENISHMENT":
        targets = resolve_skus(rule["target"], products)
        if bought_skus & targets:
            return LabelCheck(label, True, kind, True, candidate_skus=bought_skus & targets)
        return LabelCheck(label, True, kind, False,
                          ["no purchase history for the target product: this is a cross-sell, not a replenishment"],
                          candidate_skus=targets)
    if kind == "TRADE_UP":
        src, dst = resolve_skus(rule["from"], products), resolve_skus(rule["to"], products)
        reasons = []
        if not (bought_skus & src):
            reasons.append("does not buy the smaller pack it should trade up from")
        if bought_skus & dst:
            reasons.append("already buys the larger pack")
        return LabelCheck(label, True, kind, not reasons, reasons,
                          candidate_skus=set() if reasons else dst)
    # CROSS_SELL
    targets = resolve_skus(rule["target"], products)
    already = bought_skus & targets
    remaining = targets - bought_skus
    reasons = []
    if already:
        reasons.append(f"already buys {len(already)} target SKU(s): {sorted(already)}")
    if not remaining:
        reasons.append("no unbought target SKU remains")
    return LabelCheck(label, True, kind, not already, reasons, candidate_skus=remaining)
