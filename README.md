# Intelligent Sales Agent: Predictive Replenishment Platform

A working prototype for the AI-powered General Trade telecalling challenge. It predicts when each retailer will need to reorder each product, decides whom to call and why, holds the call as an AI sales assistant in the retailer's language, and captures an order only after a full read-back and a clear yes. Every confirmed order feeds back into the predictions.

> **Synthetic data.** Everything runs on the challenge's synthetic workbook (`Marico_Synthetic_Data.xlsx`). No figure here is real company data.
> **Simulated calls.** Calls happen in the browser; no phone number is ever dialled.

```
workbook ─► ingestion + data-quality checks ─► replenishment predictions (per retailer × SKU)
        ─► next best action + today's call queue ─► simulated call (text or voice, AI or rule-based)
        ─► order draft ─► read-back ─► explicit yes ─► confirmed order (stock re-checked, idempotent)
        ─► stock ledger + purchase evidence ─► predictions and queue refresh  (the learning loop)
```

## What it does

- **Replenishment intelligence:** for 1,000 retailer × SKU pairs, the system estimates:
  - the reorder interval;
  - the expected reorder date;
  - a suggested quantity;
  - what the retailer's own distributor can supply now;
  - a confidence level with reasons.

  Each prediction comes with a plain-language explanation. The system says so when the data is too thin. The workbook has one dated order per pair, so no prediction reaches HIGH confidence.
- **Next best action:** for each retailer, whether to call now, schedule a call, handle a callback or complaint, escalate, or skip, with the reason and a transparent score. Hard rules always win:
  - do-not-call;
  - open complaints;
  - pending hand-overs to a person;
  - contact limits;
  - calling windows;
  - stock-only constraints.
- **AI telecalling:** an explicit call state machine and a tool gateway. The model proposes and the server decides.
  - **Identity:** confirmed before anything is disclosed. The agent says it is an AI.
  - **Products and quantities:** products are resolved against the catalogue, and boxes are never converted to pieces by guesswork. Stock comes only from the mapped distributor, and prices are billing prices only.
  - **Selling:** at most one cross-sell, with no discounts.
  - **Exceptions:** callbacks, complaints, escalation to a person, and do-not-call honoured mid-call.
  - **Language switching:** the agent follows the retailer mid-call.
  - **Output guards:** block disclosure before verification, discount promises, unsupported prices, unfaithful read-backs and claims about the retailer's shelf.
- **Orders:**
  - confirmed only when the latest retailer message clearly says yes to the read-back that was the agent's last message;
  - the stock check is repeated inside the confirming transaction;
  - idempotent, so a repeated yes never creates a duplicate;
  - every order keeps the retailer's exact words.
- **Live agent dashboard (home screen):** one screen to run a call and watch everything it does. Pick a retailer, set the simulated time, press **Start Call**, then press **Hold to talk** (or type) and answer as the shopkeeper.
  - **Voice panel:** the call controls, with an animated orb that shows whether the agent is idle, listening, processing or speaking. With Sarvam voice the orb follows the live microphone level and the reply audio; with browser voice it animates from the call state.
  - **Live transcript:** a chat view of the call. Each agent turn shows its language and how long speech-to-text, the AI engine and text-to-speech took, with a Replay button.
  - **Tool calls:** every tool the agent called, grouped by turn, with input, result (OK or the blocking error) and each state change with the number of tools it unlocks.
  - **Session state:** identity, the privacy gate, order status, active tools, language heard and spoken, the pre-call brief and the call's audit log.
  - **Cart & order:** the order lines and the order JSON, including the retailer's exact words of confirmation.

  **End & Reset** clears the retailer's test calls and orders so the same shop can be called again.
- **Operator console** (the **Console** link): nine pages (overview, replenishment, call queue, Retailer 360, live call, orders, exceptions, analytics, data quality and settings). Every figure is computed from stored records and labelled with its source.

## Submission files

| File | What it is |
|---|---|
| [submission/Marico_AI_Sales_Agent_Presentation.pdf](submission/Marico_AI_Sales_Agent_Presentation.pdf) ([.pptx](submission/Marico_AI_Sales_Agent_Presentation.pptx)) | 16 slides with speaker notes, covering deliverables A to E: the problem, the live agent dashboard, surprise scenarios, architecture and technology stack, the six call gates, business logic (when to call, what and how much to recommend, cross-sell, escalation), proof, business impact, scaling to 5 lakh retailers with unit economics, and the roadmap to production |
| [docs/study_guide.html](docs/study_guide.html) | Interactive guide to the design: route map, decisions and trade-offs, bugs found, flashcards (download and open in a browser) |
| [docs/testing_report.md](docs/testing_report.md) | Generated test results, including the live check in every language |

## Quick start

You need [uv](https://docs.astral.sh/uv/) (Python 3.12+) and Node 20+. From the project root folder:

```bash
./start.sh           # installs dependencies on the first run, then starts the backend and the dashboard
```

Open <http://localhost:5173> in Chrome and allow the microphone. Ctrl+C stops both servers.

To start the two parts by hand instead (for example on Windows):

```bash
# 1. backend: loads the workbook on first start
cd backend
uv sync
uv run uvicorn app.main:create_app --factory --reload --port 8000

# 2. console, in a second terminal
cd frontend
npm install
npm run dev          # http://localhost:5173 opens the live agent dashboard
```

API documentation is at <http://localhost:8000/docs>.

**Keys are optional.** Without any keys the full demo runs in rule-based mode. To enable the AI engine (Gemini) and Sarvam voice, put the keys in the root `.env` file; [INSTRUCTIONS.md](INSTRUCTIONS.md) explains each one. Keys are never shown, logged or returned by the API.

| | No key | With key |
|---|---|---|
| Conversation | **RULE-BASED MODE** badge: deterministic, English and romanised Hindi, fixed wording, the same gates and guards | **AI MODE (Gemini)**, `gemini-3.5-flash-lite` with `gemini-3.1-flash-lite` as fallback: all 10 workbook languages, each in its own script, English gloss under every message. Claude (`LLM_PROVIDER=anthropic`) is still supported as an alternative |
| Voice | Browser speech (Web Speech API) where the browser supports the language; typed text always works | Sarvam speech-to-text (all 11 languages) and text-to-speech (all except Assamese, shown as text) |

The fallback is never silent: the console shows the active mode and the reason for it.

## Demo

**Quickest test:** open <http://localhost:5173>, choose the **R024 · Hindi order** preset, press **Start Call** and answer by voice or text (the scenario hints under the transcript give a line for each of the 19 workbook scenarios). Press **End & Reset** to call the same retailer again.

[docs/06_demo_script.md](docs/06_demo_script.md) is a 15-minute script. Pin the business clock to 20 Nov 2026 12:30, then:
1. Walk through the intelligence and the queue.
2. Place an order on a Hinglish call, including a change after the read-back.
3. Run one-line exceptions: a busy retailer, a wrong number, out of stock, a discount request, do-not-call, a language switch and a request for a person.
4. Show the learning loop on Retailer 360.

## Tests

```bash
cd backend  && uv run pytest              # 753 tests: rules, engines, state machine, 25 call scenarios, voice, end-to-end loop
cd frontend && npm test && npm run typecheck
cd frontend && npm run e2e                # browser walkthrough (rule-based engine, fresh database, fixed clock, Chrome; see docs/testing_notes.md)
cd frontend && npm run e2e:agent          # the live agent dashboard: an order call, End & Reset, a do-not-call refusal
cd backend  && uv run python scripts/testing_report.py   # regenerates docs/testing_report.md
```

`uv run pytest -m llm` and `uv run pytest -m voice_live` call the live AI engine (Gemini, or Claude if selected) and Sarvam. They are excluded by default because they cost money, and they skip without keys.

## Repository

```
backend/    FastAPI app (app/), tests (tests/), report generator (scripts/)
  app/ingestion      workbook loading and data-quality validation
  app/intelligence   replenishment, next best action, evaluation
  app/conversation   state machine, tool gateway, guards, rule-based, Gemini and Claude engines, orchestrator
  app/services       catalogue, quantities, pricing, inventory ledger, orders, exceptions, do-not-call
  app/voice          Sarvam client and voice capabilities
  app/api            REST routers
frontend/   React + TypeScript + Tailwind console (src/), browser walkthrough (e2e/)
config/     intelligence.yaml: every threshold and weight, hashed into each run
docs/       analysis, architecture, methodology, conversation design, testing, demo, impact, scaling
data/       local SQLite database (created on first run)
```

## Documentation

| Doc | Contents |
|---|---|
| [01 Data analysis](docs/01_data_analysis.md) and [validation report](docs/data_validation_report.md) | What is in the workbook and every data-quality issue found |
| [02 Architecture](docs/02_architecture.md) | Requirements, modules, database, LLM and voice design, API, frontend |
| [03 Intelligence methodology](docs/03_intelligence_methodology.md) and [evaluation report](docs/evaluation_report.md) | How predictions and next best actions are computed, and how they are evaluated |
| [04 Conversation and orders](docs/04_conversation_and_orders.md) | State machine, gates, tools, quantity rules, confirmation protocol, exceptions |
| [05 Testing and plan](docs/05_testing_and_plan.md) and [testing report](docs/testing_report.md) | Test strategy, results and what is not verified |
| [06 Demo script](docs/06_demo_script.md) | Step-by-step demo |
| [07 Business impact](docs/07_business_impact.md) | Measured activity, system outputs, scenarios and assumptions, kept apart |
| [08 Scaling and cost](docs/08_scaling_and_cost.md) | Roadmap to 5 lakh calls a day, peak-load maths, cost per call and per order |

## Known limitations

- **Gemini response times vary with Google's load.**
  - **Measured:** across the 12-language run the median per language was 4.6–19.5 seconds per turn, with spikes when Google reported overload (429/5xx). Each overload gets a retry on the fallback model, then one more on the main model; one turn in the whole run still failed and the agent asked the retailer to repeat.
  - **Mitigation:** a free-tier key gets the lowest priority. Linking billing to the key's Google Cloud project should make it steadier (not yet measured).
- **Gemini passes a live order call in every language:** all 10 workbook languages plus English and Hinglish, each spoken in its own script (`pytest -m llm`; results in [docs/testing_report.md](docs/testing_report.md)). The correct product and quantity were ordered every time, with the greeting and read-back in the right script. Live testing found five problems, all fixed:
  - products added that the retailer never asked for;
  - a Tamil "place the order" the confirmation checker did not understand;
  - an Odia shop greeted in Marathi;
  - typed Hinglish read back in Devanagari;
  - Marathi "नको" not read as a no.

  The 19 scripted scenarios with exact wording run on the rule-based engine.
- **Claude** remains a supported engine but has never run live: the account had no API credit.
- **Sarvam** is live-tested with one round trip (speech generated, then transcribed back). It offers no Assamese voice, and its recognition returns no confidence score.
- **Rule-based mode** understands English and romanised Hindi only. Retailers who speak another language are offered a callback or a person.
- **Reorder timing cannot be backtested** on this workbook (one dated order per pair). The harness is ready for real order history.
- **The prototype is single-node:** SQLite, in-process event handling, simulated telephony. Doc 08 covers production.
