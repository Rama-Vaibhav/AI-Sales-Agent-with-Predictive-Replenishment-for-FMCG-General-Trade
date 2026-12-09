"""Product catalogue and the product resolver (docs/04 §4.4).

Pipeline: normalise (lower-case, Hinglish synonyms, pack-size extraction) -> candidates (SKU id, curated
aliases, brand / name / category tokens, fuzzy brand spelling) -> filters (explicit pack size, container
word, relative size) -> decision. Relative words ("small", "bada") narrow the set but never settle the
choice alone, and the retailer's history may be used to *offer* a likely SKU, never to pick it silently.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import PROJECT_ROOT
from app.db.models import Product, ProductAlias

ALIASES_FILE = PROJECT_ROOT / "config" / "product_aliases.yaml"

_SYNONYMS = {
    "tel": "oil", "tail": "oil", "nariyal": "coconut", "naariyal": "coconut", "ltr": "litre", "liter": "litre",
    "litres": "litre", "liters": "litre", "lt": "litre", "l": "litre", "gm": "g", "gms": "g", "gram": "g",
    "grams": "g", "gr": "g", "kilo": "kg", "kgs": "kg", "kilogram": "kg", "mls": "ml", "deodrant": "deodorant",
    "jel": "gel", "oat": "oats", "honeys": "honey", "creme": "cream", "kreem": "cream",
    # common phonetic / speech-to-text spellings of brand names
    "parashoot": "parachute", "parasoot": "parachute", "parachut": "parachute", "parashute": "parachute",
    "safola": "saffola", "safolla": "saffola", "saffolla": "saffola", "setwet": "set wet", "nihaar": "nihar",
    "leevon": "livon", "livonn": "livon",
}
_SMALL = {"small", "chhota", "chota", "chhoti", "choti", "smaller", "mini", "little"}
_BIG = {"big", "bada", "bara", "badi", "bari", "large", "larger", "bigger", "jumbo", "family"}
_LIQUID_CONTAINER = {"bottle", "bottles", "botal", "bottal", "shishi"}
_STOP = {"the", "of", "a", "an", "ka", "ki", "ke", "pack", "packs", "packet", "packets", "chahiye", "de", "do",
         "dena", "dijiye", "please", "pls", "wala", "wali", "wale", "and", "aur", "bhi", "mujhe", "hame", "hume",
         "want", "need", "give", "send", "some", "me", "us", "piece", "pieces", "pcs", "pc", "units", "unit",
         "jar", "tin", "pouch", "sachet", "sachets", "naya", "new", "one", "item", "brand", "product", "with",
         "for", "is", "it", "that", "this", "wo", "woh", "ye", "yeh", "hai", "h"} | _LIQUID_CONTAINER
_PACK = re.compile(r"(\d+(?:\.\d+)?)\s*(ml|litre|g|kg)\b")
_HALF_LITRE = re.compile(r"\b(half|aadha|adha|aadhi|adhi)\s+litre\b")


def normalise(text: str) -> str:
    text = text.lower()
    text = re.sub(r"(\d)\s*(ml|mls|l|lt|ltr|ltrs|litres?|liters?|g|gm|gms|grams?|kg|kgs|kilo)\b", r"\1 \2", text)
    words = [_SYNONYMS.get(t, t) for t in re.findall(r"[a-z0-9.]+", text)]
    out = " ".join(words)
    return _HALF_LITRE.sub("500 ml", out)


def _pack_key(qty: str, unit: str) -> tuple[int, str]:
    factor = {"ml": 1, "litre": 1000, "g": 1, "kg": 1000}[unit]
    return int(round(float(qty) * factor)), ("ml" if unit in ("ml", "litre") else "g")


def product_label(p: Product) -> str:
    return f"{p.product_name} {p.pack_size_text}"


@dataclass
class Candidate:
    product: Product
    score: int
    matched: list[str] = field(default_factory=list)


@dataclass
class ResolveResult:
    query: str
    status: str  # RESOLVED | NEEDS_CONFIRMATION | AMBIGUOUS | NOT_FOUND
    candidates: list[Candidate]
    selected_sku: str | None
    question: str | None
    history_suggestion: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def ambiguous(self) -> bool:
        return self.status in ("AMBIGUOUS", "NEEDS_CONFIRMATION")

    def as_dict(self) -> dict:
        return {"query": self.query, "status": self.status, "selected_sku": self.selected_sku,
                "question": self.question, "history_suggestion": self.history_suggestion, "notes": self.notes,
                "candidates": [{"sku_id": c.product.sku_id, "product": product_label(c.product),
                                "brand": c.product.brand, "billing_price_inr": str(c.product.billing_price_inr),
                                "selling_unit": c.product.selling_unit, "score": c.score, "matched": c.matched}
                               for c in self.candidates]}


def list_products(session: Session, brand: str | None = None, category: str | None = None) -> list[Product]:
    stmt = select(Product).order_by(Product.sku_id)
    if brand:
        stmt = stmt.where(Product.brand == brand)
    if category:
        stmt = stmt.where(Product.category == category)
    return list(session.scalars(stmt))


# --------------------------------------------------------------------------- aliases
def load_alias_file(path: Path = ALIASES_FILE) -> dict[str, list[str]]:
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    return {normalise(k): list(v) for k, v in (data.get("aliases") or {}).items()}


def sync_aliases(session: Session, path: Path = ALIASES_FILE) -> dict:
    """Idempotently replace curated aliases from the YAML file. Unknown SKUs are skipped and reported."""
    skus = set(session.scalars(select(Product.sku_id)))
    if not skus:
        return {"loaded": 0, "skipped": []}
    session.execute(delete(ProductAlias).where(ProductAlias.source == "curated"))
    loaded, skipped = 0, []
    for alias, targets in load_alias_file(path).items():
        for sku in dict.fromkeys(targets):
            if sku not in skus:
                skipped.append(f"{alias}->{sku}")
                continue
            session.add(ProductAlias(alias=alias, sku_id=sku, source="curated"))
            loaded += 1
    session.commit()
    return {"loaded": loaded, "skipped": skipped}


def _aliases(session: Session) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for a in session.scalars(select(ProductAlias)):
        out.setdefault(a.alias, set()).add(a.sku_id)
    return out


# --------------------------------------------------------------------------- resolver
def _vocabulary(products: list[Product]) -> set[str]:
    vocab: set[str] = set()
    for p in products:
        vocab |= set(normalise(f"{p.brand} {p.product_name} {p.category}").split())
    return {w for w in vocab if len(w) >= 4 and not w.isdigit()}


def _fuzzy(tokens: list[str], vocab: set[str]) -> tuple[list[str], list[str]]:
    fixed, notes = [], []
    for t in tokens:
        if t in vocab or len(t) < 4 or t.isdigit():
            fixed.append(t)
            continue
        match = difflib.get_close_matches(t, vocab, n=1, cutoff=0.8)
        if match:
            fixed.append(match[0])
            notes.append(f"'{t}' read as '{match[0]}'")
        else:
            fixed.append(t)
    return fixed, notes


def _option_text(cands: list[Candidate]) -> str:
    names = [product_label(c.product) for c in cands]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]


def resolve_product(session: Session, query: str, *, history_skus: set[str] | None = None,
                    limit: int = 8) -> ResolveResult:
    q = normalise(query)
    products = list_products(session)
    by_sku = {p.sku_id: p for p in products}
    sku_tokens = {t.upper() for t in re.findall(r"\bp\d{3}\b", q)}
    direct = [by_sku[s] for s in sorted(sku_tokens) if s in by_sku]
    if len(direct) == 1:
        c = Candidate(direct[0], 100, ["sku_id"])
        return ResolveResult(query, "RESOLVED", [c], direct[0].sku_id, None)

    pack_req = [_pack_key(m.group(1), m.group(2)) for m in _PACK.finditer(q)]
    words = _PACK.sub(" ", q).split()
    relative = "small" if _SMALL & set(words) else "big" if _BIG & set(words) else None
    liquid = bool(_LIQUID_CONTAINER & set(words))
    tokens = [t for t in words if t not in _STOP and t not in _SMALL and t not in _BIG and len(t) > 1
              and not t.replace(".", "").isdigit()]
    tokens, notes = _fuzzy(tokens, _vocabulary(products))
    norm_tokens = " " + " ".join(tokens) + " "

    scores: dict[str, Candidate] = {}

    def bump(p: Product, pts: int, why: str) -> None:
        c = scores.setdefault(p.sku_id, Candidate(p, 0, []))
        c.score += pts
        c.matched.append(why)

    for alias, skus in _aliases(session).items():
        if f" {alias} " in norm_tokens:
            for s in skus:
                bump(by_sku[s], 5, f"alias:{alias}")
    for p in products:
        brand_n = normalise(p.brand).split()
        name_n = normalise(p.product_name).split()
        cat_n = normalise(p.category).split()
        for t in tokens:
            if t in brand_n:
                bump(p, 3, f"brand:{t}")
            elif t in name_n:
                bump(p, 2, f"name:{t}")
            elif t in cat_n:
                bump(p, 1, f"category:{t}")
    cands = [c for c in scores.values() if c.score > 0]
    if not cands and pack_req:
        cands = [Candidate(p, 1, ["pack_size"]) for p in products if (p.pack_base_qty, p.pack_base_uom) in pack_req]
    if not cands:
        return ResolveResult(query, "NOT_FOUND", [], None,
                             "Sorry, I could not find that product. We have Parachute, Saffola, Livon, Set Wet and "
                             "Nihar products. Which one do you mean?", notes=notes)

    # keep the strongest matches (brand+name beats category-only noise)
    best = max(c.score for c in cands)
    cands = [c for c in cands if c.score >= best - 1] if best >= 4 else cands
    if pack_req:
        sized = [c for c in cands if (c.product.pack_base_qty, c.product.pack_base_uom) in pack_req]
        if sized:
            for c in sized:
                c.score += 3
                c.matched.append("pack_size")
            cands = sized
        else:
            notes.append("the pack size mentioned does not exist for this product")
    if liquid:
        liquid_c = [c for c in cands if c.product.pack_base_uom == "ml"]
        if liquid_c:
            cands = liquid_c
    if relative:
        lines: dict[str, list[Candidate]] = {}
        for c in cands:
            lines.setdefault(c.product.product_name, []).append(c)
        pick = min if relative == "small" else max
        cands = [pick(group, key=lambda c: c.product.pack_base_qty) for group in lines.values()]
        notes.append(f"'{relative}' narrowed to the {'smallest' if relative == 'small' else 'largest'} pack of each line")

    cands.sort(key=lambda c: (-c.score, c.product.sku_id))
    top = [c for c in cands if c.score == cands[0].score]
    cands = cands[:limit]
    hist = sorted({c.product.sku_id for c in top} & (history_skus or set()))
    suggestion = hist[0] if len(hist) == 1 else None
    if len(top) == 1:
        if relative:
            return ResolveResult(query, "NEEDS_CONFIRMATION", top, None,
                                 f"Do you mean {product_label(top[0].product)}?", suggestion or top[0].product.sku_id,
                                 notes)
        return ResolveResult(query, "RESOLVED", cands, top[0].product.sku_id, None, notes=notes)
    question = f"Which one do you mean: {_option_text(top)}?"
    if suggestion:
        question = (f"Is it the {product_label(by_sku[suggestion])} you usually take, or another one "
                    f"({_option_text([c for c in top if c.product.sku_id != suggestion])})?")
    return ResolveResult(query, "AMBIGUOUS", top, None, question, suggestion, notes)


def search_products(session: Session, query: str, limit: int = 10) -> tuple[list[Candidate], bool]:
    """Backwards-compatible search contract: ranked candidates + an ambiguity flag."""
    r = resolve_product(session, query, limit=limit)
    return r.candidates, r.ambiguous
