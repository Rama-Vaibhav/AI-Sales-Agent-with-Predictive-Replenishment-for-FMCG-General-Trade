"""Generate docs/testing_report.md from a real test run (nothing is typed in by hand except the fixed notes).

    cd backend && uv run python scripts/testing_report.py

Runs the backend suite (pytest, JUnit XML) and, if Node is available, the frontend suite (Vitest, JSON), then writes
per-area counts and the outcome of every call scenario. Live-API tests (`-m llm`, `-m voice_live`) are not run here.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
OUT = ROOT / "docs" / "testing_report.md"

AREAS = {
    "test_parsers": "Parsers (pack sizes, windows, brands)",
    "test_validation": "Workbook validation (data-quality rules)",
    "test_ingestion": "Ingestion",
    "test_clock_inventory": "Business clock and inventory (ATP, freshness)",
    "test_replenishment": "Replenishment predictions",
    "test_nba": "Next best action and call queue",
    "test_sales_logic": "Product resolution, quantities, pricing, confirmation lexicon",
    "test_orders": "Orders (drafts, confirm, idempotency, concurrency, learning loop)",
    "test_state_machine": "Call state machine (golden table, every pair) and tool permissions",
    "test_conversation_units": "Language detection, output guards, identity check",
    "test_conversation_scenarios": "Call scenarios CS01-CS19 + surprise cases (rule-based engine)",
    "test_conversation_gemini": "Gemini engine (default) with a scripted fake client",
    "test_conversation_claude": "Claude engine (alternative) with a scripted fake client",
    "test_voice": "Voice (Sarvam client against a mock server)",
    "test_analytics": "Analytics computed from stored records",
    "test_end_to_end": "Closed loop end to end",
    "test_api": "API surface",
}


def run_backend() -> list[dict]:
    with tempfile.TemporaryDirectory() as tmp:
        xml_path = Path(tmp) / "junit.xml"
        subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:warnings", f"--junitxml={xml_path}"],
                       cwd=BACKEND, check=False, capture_output=True, text=True)
        tree = ET.parse(xml_path)
    cases = []
    for tc in tree.iter("testcase"):
        outcome = "passed"
        if tc.find("failure") is not None or tc.find("error") is not None:
            outcome = "failed"
        elif tc.find("skipped") is not None:
            outcome = "skipped"
        module = tc.get("classname", "").split(".")[-1]
        cases.append({"module": module, "name": tc.get("name", ""), "outcome": outcome,
                      "time": float(tc.get("time", 0) or 0)})
    return cases


def run_frontend() -> dict | None:
    npx = shutil.which("npx")
    front = ROOT / "frontend"
    if not npx or not (front / "node_modules").exists():
        return None
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "vitest.json"
        subprocess.run([npx, "vitest", "run", "--reporter=json", f"--outputFile={out}"], cwd=front, check=False,
                       capture_output=True, text=True)
        if not out.exists():
            return None
        return json.loads(out.read_text())


def scenario_label(name: str) -> str:
    name = re.sub(r"\[.*\]$", "", name).removeprefix("test_")
    m = re.match(r"(cs\d+)_(.*)", name)
    if m:
        return f"{m.group(1).upper()} · {m.group(2).replace('_', ' ')}"
    return name.replace("_", " ")


def main() -> None:
    cases = run_backend()
    by_module: dict[str, dict[str, int]] = defaultdict(lambda: {"passed": 0, "failed": 0, "skipped": 0})
    for c in cases:
        by_module[c["module"]][c["outcome"]] += 1
    totals = {k: sum(m[k] for m in by_module.values()) for k in ("passed", "failed", "skipped")}
    front = run_frontend()

    lines = [
        "# Testing report",
        "",
        f"Generated {datetime.now().strftime('%d %b %Y %H:%M')} by `backend/scripts/testing_report.py` from an actual "
        "test run. Synthetic challenge data throughout.",
        "",
        "## Summary",
        "",
        "| Suite | Passed | Failed | Skipped |",
        "|---|---:|---:|---:|",
        f"| Backend (pytest) | {totals['passed']} | {totals['failed']} | {totals['skipped']} |",
    ]
    if front:
        lines.append(f"| Frontend (Vitest) | {front.get('numPassedTests', 0)} | {front.get('numFailedTests', 0)} | "
                     f"{front.get('numPendingTests', 0)} |")
    else:
        lines.append("| Frontend (Vitest) | not run (Node or node_modules missing) | | |")
    lines += ["", "Live-API tests are excluded from this run because they spend API credit and need keys: "
              "`pytest -m llm` (Claude) and `pytest -m voice_live` (Sarvam). Both skip cleanly without a key.", "",
              "## Backend by area", "", "| Area | File | Passed | Failed | Skipped |", "|---|---|---:|---:|---:|"]
    for module in sorted(by_module, key=lambda m: list(AREAS).index(m) if m in AREAS else 99):
        r = by_module[module]
        lines.append(f"| {AREAS.get(module, module)} | `{module}.py` | {r['passed']} | {r['failed']} | {r['skipped']} |")

    lines += ["", "## Call scenarios", "",
              "Each scenario is a scripted retailer dialogue run through the API on the rule-based engine. The test "
              "asserts backend state (call state, draft lines and versions, orders, callbacks, complaints, "
              "escalations, DNC rows, feedback, audit rows), not just the wording.", "",
              "| Scenario | Result |", "|---|---|"]
    for c in cases:
        if c["module"] == "test_conversation_scenarios":
            lines.append(f"| {scenario_label(c['name'])} | {c['outcome']} |")

    for module, title in (("test_conversation_gemini", "Gemini engine, default (fake client)"),
                          ("test_conversation_claude", "Claude engine, alternative (fake client)")):
        lines += ["", f"## {title}", "", "| Test | Result |", "|---|---|"]
        for c in cases:
            if c["module"] == module:
                lines.append(f"| {scenario_label(c['name'])} | {c['outcome']} |")

    lang_file = ROOT / "docs" / "language_check.json"
    if lang_file.exists():
        data = json.loads(lang_file.read_text())
        lines += ["", "## Live check in every language (Gemini)", "",
                  "From `tests/test_llm_live_languages.py` (`pytest -m llm`), last run written to "
                  "`docs/language_check.json`. One full order call per language, spoken in that language's own script.",
                  "", "| Language | Retailer | Ordered | Result | Greeting / read-back script | Median s per turn |",
                  "|---|---|---|---|---|---:|"]
        for lang, r in data.items():
            secs = sorted(r.get("seconds") or [0])
            ok = r.get("orders") and len(r["orders"]) == 1
            lines.append(f"| {lang} | {r.get('retailer')} | {r.get('qty')} × {r.get('product')} | "
                         f"{'order placed' if ok else 'no order (' + str(r.get('state')) + ')'} | "
                         f"{r.get('opening_script') or 'Latin'} / {r.get('read_back_script') or 'Latin'} | "
                         f"{secs[len(secs) // 2]:.1f} |")
    failed = [c for c in cases if c["outcome"] == "failed"]
    if failed:
        lines += ["", "## Failures", ""] + [f"- `{c['module']}::{c['name']}`" for c in failed]
    if front and front.get("testResults"):
        lines += ["", "## Frontend", "", "| File | Passed | Failed |", "|---|---:|---:|"]
        for f in front["testResults"]:
            name = Path(f["name"]).name
            res = f.get("assertionResults", [])
            lines.append(f"| `{name}` | {sum(a['status'] == 'passed' for a in res)} | "
                         f"{sum(a['status'] == 'failed' for a in res)} |")

    notes = (ROOT / "docs" / "testing_notes.md")
    if notes.exists():
        lines += ["", notes.read_text().strip()]
    OUT.write_text("\n".join(lines) + "\n")
    print(f"wrote {OUT} — backend {totals}, frontend "
          f"{(front or {}).get('numPassedTests', 'n/a')} passed")


if __name__ == "__main__":
    main()
