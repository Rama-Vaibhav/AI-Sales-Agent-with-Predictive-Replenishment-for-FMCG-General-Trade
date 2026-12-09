"""Command-line utilities (run from backend/):

  uv run python -m app.cli init-db [--reset]   create tables (or drop + recreate)
  uv run python -m app.cli ingest              load the workbook (idempotent)
  uv run python -m app.cli report              write docs/data_validation_report.md
  uv run python -m app.cli providers           show which LLM/voice providers are active (no secrets)
  uv run python -m app.cli run-intelligence    recompute predictions (and next best actions) for the business clock
  uv run python -m app.cli evaluate [--out]    run the evaluation harness, write docs/evaluation_report.md
"""
from __future__ import annotations

import argparse
import json
import sys

import app.db.models  # noqa: F401
from app.config import PROJECT_ROOT, Settings, load_intelligence_config
from app.core.clock import BusinessClock, active_ingestion_run
from app.core.errors import DomainError
from app.db.base import Base
from app.db.session import make_engine, make_session_factory
from app.ingestion.loader import ingest_workbook
from app.ingestion.report import render_validation_report
from app.domain.enums import Actor, RunTrigger
from app.intelligence import manager
from app.intelligence.evaluation_runs import render_evaluation_report, run_evaluation


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_init = sub.add_parser("init-db")
    p_init.add_argument("--reset", action="store_true", help="drop all tables first (deletes prototype activity)")
    sub.add_parser("ingest")
    p_rep = sub.add_parser("report")
    p_rep.add_argument("--out", default=str(PROJECT_ROOT / "docs" / "data_validation_report.md"))
    sub.add_parser("providers")
    p_run = sub.add_parser("run-intelligence")
    p_run.add_argument("--retailer", default=None)
    p_eval = sub.add_parser("evaluate")
    p_eval.add_argument("--out", default=str(PROJECT_ROOT / "docs" / "evaluation_report.md"))
    args = parser.parse_args(argv)

    settings = Settings()
    if args.cmd == "providers":
        print(json.dumps(settings.provider_status(), indent=2))
        return 0
    engine = make_engine(settings.resolved_database_url)
    factory = make_session_factory(engine)
    if args.cmd == "init-db":
        if args.reset:
            Base.metadata.drop_all(engine)
            print("Dropped all tables.")
        Base.metadata.create_all(engine)
        print(f"Tables ready at {settings.resolved_database_url}")
        return 0
    if args.cmd == "ingest":
        Base.metadata.create_all(engine)
        cfg = load_intelligence_config(settings.intelligence_config_file)
        try:
            summary = ingest_workbook(factory, settings, cfg)
        except DomainError as exc:
            print(f"Ingestion failed: {exc.message}", file=sys.stderr)
            for line in exc.details.get("errors", []):
                print(f"  - {line}", file=sys.stderr)
            return 1
        out = summary.as_dict()
        if not summary.skipped and summary.status == "SUCCESS":
            from app.services.catalog import sync_aliases
            with factory() as session:
                out["aliases"] = sync_aliases(session)
        print(json.dumps(out, indent=2, default=str))
        return 0
    if args.cmd == "report":
        with factory() as session:
            run = active_ingestion_run(session)
            if run is None:
                print("No active ingestion run; run `ingest` first.", file=sys.stderr)
                return 1
            content = render_validation_report(session, run.id)
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(content)
        print(f"Wrote {args.out}")
        return 0
    cfg = load_intelligence_config(settings.intelligence_config_file)
    if args.cmd == "run-intelligence":
        with factory() as session:
            clock = BusinessClock(settings, session).state()
            out = manager.refresh(session, clock, cfg, trigger=RunTrigger.MANUAL, retailer_id=args.retailer,
                                  actor=Actor.OPERATOR)
        print(json.dumps(out, indent=2, default=str))
        return 0
    if args.cmd == "evaluate":
        with factory() as session:
            clock = BusinessClock(settings, session).state()
            manager.ensure_current(session, clock, cfg)
            result = run_evaluation(session, clock, cfg, trigger=RunTrigger.MANUAL)
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(render_evaluation_report(result))
        print(f"Wrote {args.out}")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
