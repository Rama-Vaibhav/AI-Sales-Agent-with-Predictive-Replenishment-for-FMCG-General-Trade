# 05 · Testing Strategy, Assumptions, Evaluation Mapping and Phased Plan

## 5.1 Testing strategy

Every test asserts **backend state** (rows, statuses, quantities, versions, ledger), never just convincing LLM text.

| Layer | Scope | Tooling |
|---|---|---|
| **Unit** | Pack-size, window and brand parsers. Each DQ validator. Interval estimator (each method, clamps, half-up rounding, shrinkage). Confidence points and tiers. Status thresholds. Quantity bounds. Every NBA gate, scoring and timing. Product resolver. Quantity normaliser (table-driven, every row of doc 04 §4.5). Decimal pricing. ATP ledger. **Exhaustive state-machine transition table.** Confirmation-protocol checks. Output guards. Language detection | pytest |
| **Integration** | Ingestion end-to-end (row counts, derived snapshot date, DQ01–DQ19 detected). Append-only prediction runs (`is_current` flips, history kept). Transactional confirm with stock re-check. **Idempotency** (same key → same order). **Concurrency** (two simultaneous confirms → exactly one order). **Stock contention** (two retailers on one distributor cannot jointly over-commit ATP). DNC enforced at the API | pytest + httpx TestClient on a temp SQLite DB |
| **Scenario** | **All 19 Call_Scenarios** plus the challenge's surprise scenarios. Each is a scripted retailer dialogue (Hindi, Hinglish or English) with expected backend state | The scripts run on the **rule-based engine** on every test run (`tests/test_conversation_scenarios.py`). The **Claude engine** is covered two ways. A scripted fake client (`tests/test_conversation_claude.py`, no key needed) tests the tool loop, transcript replay, guards, the confirmation gates and failure handling. One live test (`tests/test_llm_live.py`, `pytest -m llm`, skipped without a key) checks a full call against the real API. Running all 19 scripts against live Claude has **not** been done: no key was available (see `docs/testing_report.md`, "Not verified") |
| **Intelligence cases** | The brief's 15 cases (§5.2) | Workbook rows where they exist, otherwise **test-only fixtures** that are never loaded into the demo DB |
| **End-to-end** | The 12-step loop in §5.3 (`tests/test_end_to_end.py`, plus `test_orders.py::test_learning_loop_after_confirmation_case15`) | pytest against the real ingested workbook |
| **Frontend** | Typecheck, build, unit tests for formatting, API errors, voice helpers and status colours. A scripted browser walkthrough of every page and one full call (`npm run e2e`) | tsc, Vite, Vitest, playwright-core with the installed Chrome |

**Test report:** `pytest --junitxml` + a generated `docs/testing_report.md` (pass/fail per scenario with the asserted state). Failures are reported as they happen, not hidden.

## 5.2 Predictive intelligence test cases (brief §19)

| # | Case | Data source | Key assertion |
|---|---|---|---|
| 1 | Sufficient history | Fixture with 4 dated events | Method OBSERVED_BLENDED; HIGH only if score ≥ 80 and CV low |
| 2 | Only one purchase | Workbook (every pair) | CONSUMPTION_IMPLIED; tier ≤ MEDIUM |
| 3 | Irregular intervals | Fixture (CV > 0.35) | No 40-point evidence; tier ≤ MEDIUM |
| 4 | Missing history | Fixture: retailer with no rows | INSUFFICIENT_DATA; no opportunity; NBA = NO_ACTION |
| 5 | Multiple SKUs, different patterns | Workbook R068 | Per-SKU intervals differ (10, 23, 30, 33, 34…) |
| 6 | Overdue | Workbook R068 P007 | OVERDUE, d = −9 |
| 7 | Upcoming | Workbook R059 P009 | APPROACHING_REORDER, d = +6 |
| 8 | Stale inventory | Clock mode `today` | `inventory_fresh = false`; disclosure text present; fulfillability halved in NBA |
| 9 | Insufficient stock | Workbook R059 P001 (D006 ATP 0) | INVENTORY_CONSTRAINED |
| 10 | DNC with a high opportunity | Workbook R001 (6 overdue) | SKIP_CALL; `POST /calls` → 409 |
| 11 | Pending callback | Created by the CS02 flow | SCHEDULE_CALLBACK at the requested time; CALL_NOW within grace |
| 12 | Unresolved complaint | Created by the CS06 flow | RESOLVE_COMPLAINT; no sales call |
| 13 | New retailer, no history | Fixture | INSUFFICIENT_DATA; NO_ACTION with explanation |
| 14 | Duplicate transactions | Fixture with a duplicate source row | Ingestion flags a DQ ERROR or de-duplicates by natural key per policy; predictions use one event |
| 15 | New confirmed order changes predictions | E2E | After the order: n = 1, OBSERVED_BLENDED, NOT_DUE, new `run_id`, old prediction kept with `is_current = false` |

**NBA cases:** DNC beats a high opportunity · calling window beats urgency (scheduled, not called) · callback timing respected · OOS-only opportunities → NO_ACTION (constrained list) · 3 failed attempts → NO_ACTION, and a 4-hour gap → SCHEDULE_CALL · complaint takes precedence over sales · LOW confidence lowers the score (with the same value and urgency, a LOW-confidence retailer ranks below a MEDIUM one) · no-opportunity → NO_ACTION with a next review date.

## 5.3 End-to-end integration test
1. Ingest the workbook.
2. Run replenishment.
3. Run NBA.
4. Pick a CALL_NOW retailer (fixed clock inside its window).
5. `POST /calls`, and assert that the context snapshot contains its predictions.
6. Scripted dialogue accepts the recommended SKU.
7. Capture the quantity.
8. Stock is validated (ATP reduced only after confirmation).
9. Read-back, then a strong affirmation.
10. The order is persisted (1 row, correct total in `Decimal`).
11. Ledger and `purchase_events` rows exist.
12. The automatic re-run shows the pair NOT_DUE with n = 1, and the NBA for that retailer has been regenerated.

## 5.4 Business assumptions (used only in the impact assessment, always labelled)

| ID | Assumption | Use |
|---|---|---|
| B01 | A human telecaller completes ~80–120 retailer calls a day | Productivity comparison |
| B02 | An AI call takes 2–4 minutes when connected; ~60% of attempts connect | Capacity and cost model |
| B03 | Calling hours are 10:00–19:00 IST. The workbook's window mix (40% prefer 17:00–19:00) drives peak load | Scaling: peak concurrency |
| B04 | LLM, STT, TTS and telephony costs are taken from public price lists at the time of writing, with sources cited | Cost per call and per order |
| B05 | Uplift from prioritisation and recommendations is **not** measured in this prototype | Shown only as scenarios ("if conversion rises from X to Y"), never as results |

## 5.5 Business impact: how it will be presented
Results are kept in four separate buckets so they are never blurred (written up in [doc 07](07_business_impact.md)):

1. **Measured from prototype activity:** calls, connects, conversion, order value, AOV, recommendation acceptance, exceptions. All are read from DB records.
2. **System outputs:** opportunities found, fulfillable versus constrained value, the confidence mix, queue composition.
3. **Hypothetical production scenarios:** sensitivity tables built on B01–B05.
4. **Assumptions:** listed explicitly.

No revenue uplift or accuracy is claimed without evidence.

## 5.6 Challenge evaluation mapping

| Criterion (weight) | How the prototype earns it |
|---|---|
| Working prototype (25%) | A runnable local stack: ingestion → intelligence → queue → live call (voice and text) → confirmed order → learning loop. All 19 scenarios automated against backend state |
| Conversation quality (20%) | Native-language opening, AI disclosure, personalised discovery that doesn't presume shelf stock, one non-pushy cross-sell, natural read-back, English gloss, language switching |
| Business logic and personalisation (20%) | Explainable per-SKU replenishment, NBA with hard gates and transparent weights, validated cross-sell, distributor-scoped ATP, billing-price maths, documented answers to *when to call, what, how much, when to cross-sell, when to escalate* |
| Architecture and integration (15%) | Modular monolith with clean boundaries, a shared DB, tool gateway plus state machine, provider abstractions with honest fallbacks, structured order output, OpenAPI |
| Exception handling and reliability (10%) | The §4.9 matrix, idempotency, transactions, stock re-check, guards, timeouts, audit log |
| Commercial thinking and scalability (10%) | Impact assessment (four buckets), roadmap to 5 lakh calls a day with throughput and cost maths, batch plus event-driven intelligence, consent and DNC at scale |

## 5.7 Production scaling roadmap (written in full in [doc 08](08_scaling_and_cost.md))
Topics to cover:

- **Telephony:** SIP trunks or CPaaS with streaming audio, consent-based dialling, DND/TRAI compliance.
- **Dialling:** a pacing dialler driven by the NBA queue, and smoothing for the evening peak (40% of retailers prefer 17:00–19:00).
- **Infrastructure:** worker pools per stage, PostgreSQL with read replicas, Redis for session state and locks, Kafka or a managed queue for call, order and inventory events, dead-letter queues and idempotent consumers.
- **Speech and LLM capacity:** streaming STT, TTS and LLM concurrency planning; rate limits and backoff; regional language capacity.
- **Intelligence refresh:** nightly batch intelligence, event-driven incremental updates (order confirmed, inventory refresh), prediction expiry, stale-data detection.
- **Operations and data:** observability (traces per call and turn, quality sampling), data security and PII minimisation, the consent ledger, disaster recovery.
- **Peak-load maths:** about 500k calls over 9 hours is roughly 15 call starts per second on average. The concentrated evening window drives a peak of thousands of concurrent channels; Phase 10 derives this explicitly with the assumptions above.

## 5.8 Phased implementation plan

Every phase ends with tests run, results reported honestly, failures fixed, and a written list of the limits that remain.

| Phase | Deliverables | Exit criteria |
|---|---|---|
| **1. Analysis and design** *(this phase)* | Docs 01–05 | Your approval |
| **2. Backend and database** | `uv` project, FastAPI skeleton, config, business clock, SQLAlchemy models (all tables), idempotent ingestion with validation and DQ report, retailer / product / inventory (ATP) / history APIs, audit logger, `.env.example` | Ingestion tests detect DQ01–DQ19; API tests green; row counts match the workbook |
| **3. Predictive Replenishment** | Estimators, quantity, confidence, status, explanations, append-only persistence, run logs, evaluation (quantity backtest, timing harness, diagnostics), APIs | Unit tests for every rule; computed distribution reported; evaluation report generated |
| **4. Next Best Action** | Gates G1–G7, scoring, timing, objectives, explanations, lifecycle, APIs | Every NBA test case green; queue composition reported |
| **5. Sales business logic** | Product resolver and aliases, quantity normaliser, pricing, draft and confirm services (idempotent, transactional), cross-sell and assortment engine, exception services, DNC registry | Table-driven tests green; concurrency and idempotency tests green |
| **6. Conversational AI** | State machine, tool gateway, Claude provider, rule-based provider, orchestrator, guards, multilingual detection, context builder | All 19 scenarios green on the rule-based engine, and on Claude when a key exists |
| **7. Voice** | Sarvam adapters (STT/TTS), browser Web Speech adapter, capability matrix, audio endpoint, failure handling | Per-language capability verified and documented; failure paths tested |
| **8. Frontend** | All nine pages wired to real APIs; live call UI with mic and playback | Typecheck and build clean; manual walkthrough of every page; no hard-coded figures |
| **9. Testing and refinement** | Full suite, E2E loop, scenario report, fixes | Everything green or explicitly documented |
| **10. Final delivery** | README, install guide, architecture, ER, state machine, methodology, API docs, testing report, demo script, business impact, scaling roadmap and cost model | A clean-clone install works end to end |

## 5.9 Risks and mitigations

| Risk | Mitigation |
|---|---|
| Speech recognition in noisy, code-mixed Indian retail speech | Confidence-gated clarification, text fallback, Sarvam models built for Indic code-mixing |
| LLM latency in a voice loop | Low effort for conversational turns, prompt caching, a compact per-turn state message. Fast mode is an option. Latency is measured on the scenario suite |
| The rule-based fallback understands little | Scoped to English and Hinglish, labelled in the UI, used only when there is no key or as a safety net |
| Synthetic-data artefacts (random days-since, non-geographic distributors) | Stated in docs and analytics; no conclusions drawn from them |
| Demo-time calling-window mismatch | Business clock `fixed` mode (audited); never a DNC bypass |
