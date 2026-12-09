"""Render the data validation report (markdown) for an ingestion run."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import DataQualityIssue, IngestionRun
from app.domain.enums import Severity

_ORDER = {Severity.ERROR: 0, Severity.WARN: 1, Severity.INFO: 2}


def render_validation_report(session: Session, run_id: int) -> str:
    run = session.get(IngestionRun, run_id)
    if run is None:
        raise ValueError(f"No ingestion run {run_id}")
    issues = session.scalars(select(DataQualityIssue).where(DataQualityIssue.ingestion_run_id == run_id)).all()
    issues = sorted(issues, key=lambda i: (_ORDER[i.severity], i.doc_ref or "ZZ", i.code, i.id))
    lines = [
        "# Data Validation Report",
        "",
        "Generated automatically by the ingestion pipeline (`app/ingestion/validate.py`). "
        "All workbook data is synthetic and illustrative.",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Ingestion run | {run.id} |",
        f"| Status | **{run.status.value}** |",
        f"| Source file | `{run.source_file.split('/')[-1]}` |",
        f"| SHA-256 | `{run.file_sha256[:16]}…` |",
        f"| Derived snapshot date | {run.snapshot_date} |",
        f"| Inventory Last_Updated | {run.inventory_snapshot_date} |",
        f"| Issues | {run.error_count} error · {run.warning_count} warning · {run.info_count} info |",
        "",
        "## Row counts",
        "",
        "| Sheet | Rows loaded |",
        "|---|---:|",
    ]
    lines += [f"| {k} | {v} |" for k, v in run.row_counts.items()]
    lines += ["", "## Issues", "",
              "`Doc` refers to the issue table in [01_data_analysis.md](01_data_analysis.md).", "",
              "| Severity | Code | Doc | Where | Finding |", "|---|---|---|---|---|"]
    for i in issues:
        where = " · ".join(x for x in (i.sheet, i.column, i.row_ref) if x) or "—"
        msg = i.message.replace("|", "\\|")
        lines.append(f"| {i.severity.value} | `{i.code}` | {i.doc_ref or ''} | {where} | {msg} |")
    lines += ["", "## Not detectable from the workbook (documented manually)", "",
              "- **DQ13**: the challenge document's example retailer 'Sharma ji' best matches R001 Sharma Traders, "
              "which is Do-Not-Call. The demo uses eligible retailers instead.", ""]
    return "\n".join(lines)
