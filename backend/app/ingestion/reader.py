"""Read the workbook into plain Python rows, preserving Excel row numbers. Never writes to it."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from openpyxl import load_workbook


@dataclass
class SheetData:
    name: str
    columns: list[str]
    rows: list[dict]  # each row has "_row" = Excel row number


@dataclass
class RawWorkbook:
    path: Path
    sha256: str
    sheets: dict[str, SheetData] = field(default_factory=dict)
    readme: dict[str, str] = field(default_factory=dict)


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _clean(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


def read_workbook(path: Path) -> RawWorkbook:
    if not path.exists():
        raise FileNotFoundError(f"Workbook not found: {path}")
    raw = RawWorkbook(path=path, sha256=file_sha256(path))
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            values = list(ws.iter_rows(values_only=True))
            if ws.title == "README":
                for row in values[1:]:
                    if row and row[0] is not None:
                        key = str(row[0]).strip()
                        val = "" if len(row) < 2 or row[1] is None else str(row[1]).strip()
                        raw.readme[key] = val
                continue
            if not values:
                raw.sheets[ws.title] = SheetData(ws.title, [], [])
                continue
            header = [str(c).strip() if c is not None else "" for c in values[0]]
            rows: list[dict] = []
            for idx, row in enumerate(values[1:], start=2):
                if row is None or all(v is None or (isinstance(v, str) and not v.strip()) for v in row):
                    continue
                record = {header[i]: _clean(row[i]) if i < len(row) else None
                          for i in range(len(header)) if header[i]}
                record["_row"] = idx
                rows.append(record)
            raw.sheets[ws.title] = SheetData(ws.title, [h for h in header if h], rows)
    finally:
        wb.close()
    return raw
