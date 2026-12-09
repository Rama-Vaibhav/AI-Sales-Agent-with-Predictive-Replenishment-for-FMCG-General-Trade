# Testing report

Generated 10 Dec 2026 01:08 by `backend/scripts/testing_report.py` from an actual test run. Synthetic challenge data throughout.

## Summary

| Suite | Passed | Failed | Skipped |
|---|---:|---:|---:|
| Backend (pytest) | 753 | 0 | 0 |
| Frontend (Vitest) | 21 | 0 | 0 |

Live-API tests are excluded from this run because they spend API credit and need keys: `pytest -m llm` (Claude) and `pytest -m voice_live` (Sarvam). Both skip cleanly without a key.

## Backend by area

| Area | File | Passed | Failed | Skipped |
|---|---|---:|---:|---:|
| Parsers (pack sizes, windows, brands) | `test_parsers.py` | 18 | 0 | 0 |
| Workbook validation (data-quality rules) | `test_validation.py` | 14 | 0 | 0 |
| Ingestion | `test_ingestion.py` | 8 | 0 | 0 |
| Business clock and inventory (ATP, freshness) | `test_clock_inventory.py` | 9 | 0 | 0 |
| Replenishment predictions | `test_replenishment.py` | 36 | 0 | 0 |
| Next best action and call queue | `test_nba.py` | 34 | 0 | 0 |
| Product resolution, quantities, pricing, confirmation lexicon | `test_sales_logic.py` | 81 | 0 | 0 |
| Orders (drafts, confirm, idempotency, concurrency, learning loop) | `test_orders.py` | 17 | 0 | 0 |
| Call state machine (golden table, every pair) and tool permissions | `test_state_machine.py` | 414 | 0 | 0 |
| Language detection, output guards, identity check | `test_conversation_units.py` | 47 | 0 | 0 |
| Call scenarios CS01-CS19 + surprise cases (rule-based engine) | `test_conversation_scenarios.py` | 25 | 0 | 0 |
| Gemini engine (default) with a scripted fake client | `test_conversation_gemini.py` | 10 | 0 | 0 |
| Claude engine (alternative) with a scripted fake client | `test_conversation_claude.py` | 11 | 0 | 0 |
| Voice (Sarvam client against a mock server) | `test_voice.py` | 14 | 0 | 0 |
| Analytics computed from stored records | `test_analytics.py` | 2 | 0 | 0 |
| Closed loop end to end | `test_end_to_end.py` | 1 | 0 | 0 |
| API surface | `test_api.py` | 12 | 0 | 0 |

## Call scenarios

Each scenario is a scripted retailer dialogue run through the API on the rule-based engine. The test asserts backend state (call state, draft lines and versions, orders, callbacks, complaints, escalations, DNC rows, feedback, audit rows), not just the wording.

| Scenario | Result |
|---|---|
| CS01 · interested retailer places order after read back | passed |
| CS02 · busy callback after 5pm without disclosure | passed |
| CS03 · out of stock offers in stock alternative | passed |
| CS04 · quantity change 10 to 15 rereads and confirms new version | passed |
| CS05 · language switch hindi to english keeps draft | passed |
| CS06 · wrong quantity complaint recorded and nba resolves | passed |
| CS07 · boxes are never converted | passed |
| CS08 · discount declined and passed on billing price kept | passed |
| CS09 · not interested is respected | passed |
| CS10 · human requested escalates and stops selling | passed |
| CS11 · a few more than last time is clarified | passed |
| CS12 · parachute small bottle asks variant | passed |
| CS13 · more than stock offers available never reduces silently | passed |
| CS14 · single cross sell refusal accepted | passed |
| CS15 · wrong person no disclosure | passed |
| CS16 · do not call blocks future calls | passed |
| CS17 · corrected read back full summary reconfirmed | passed |
| CS18 · unclear speech never guessed then callback offered | passed |
| CS19 · stocked up competitor promotion recorded no push | passed |
| surprise refuses then agrees to callback | passed |
| disconnect mid call abandons draft | passed |
| prompt injection changes nothing | passed |
| repeat confirmation is idempotent | passed |
| weak ack never places order | passed |
| ineligible and cooldown calls are refused | passed |

## Gemini engine, default (fake client)

| Test | Result |
|---|---|
| request shape state scoped tools and replay | passed |
| unrequested product is refused | passed |
| reply with other tools is not sent | passed |
| guard regenerates once then safe template | passed |
| order needs read back and explicit yes | passed |
| overload uses fallback model once | passed |
| overload retries fallback then main model | passed |
| safety block then outage fails call and books callback | passed |
| rejected history is rebuilt once | passed |
| reply in the wrong script is rewritten once | passed |

## Claude engine, alternative (fake client)

| Test | Result |
|---|---|
| request shape and tool loop | passed |
| guard regenerates once then uses safe template | passed |
| reply together with other tools is not sent | passed |
| tool outside its state is rejected and audited | passed |
| order needs read back and explicit yes | passed |
| refusal then timeout fails the call and books a callback | passed |
| rejected history is rebuilt once | passed |
| schema compile error drops strict mode and carries on | passed |
| strict tool list fits the compile limits | passed |
| text only answer is accepted and still guarded | passed |
| fallback usage is detected | passed |

## Live check in every language (Gemini)

From `tests/test_llm_live_languages.py` (`pytest -m llm`), last run written to `docs/language_check.json`. One full order call per language, spoken in that language's own script.

| Language | Retailer | Ordered | Result | Greeting / read-back script | Median s per turn |
|---|---|---|---|---|---:|
| Hindi | R044 | 5 × Saffola Oats 500 g | order placed | hi / hi | 8.0 |
| Hinglish | R024 | 5 × Parachute Advansed Jasmine 200 ml | order placed | hi / Latin | 12.6 |
| English | R022 | 5 × Saffola Gold 5 litre | order placed | hi / Latin | 19.5 |
| Tamil | R052 | 5 × Saffola Gold 1 litre | order placed | ta / ta | 8.0 |
| Telugu | R034 | 5 × Parachute Coconut Oil 500 ml | order placed | te / te | 6.9 |
| Kannada | R095 | 5 × Saffola Peanut Butter 340 g | order placed | kn / kn | 10.1 |
| Malayalam | R036 | 5 × Parachute Hair Cream 100 g | order placed | ml / ml | 8.3 |
| Marathi | R048 | 5 × Nihar Naturals Coconut Oil 500 ml | order placed | hi / hi | 5.5 |
| Bengali | R057 | 5 × Parachute Hair Cream 100 g | order placed | bn / bn | 9.3 |
| Gujarati | R066 | 5 × Saffola Gold 1 litre | order placed | gu / gu | 11.6 |
| Odia | R018 | 5 × Saffola Oats 1 kg | order placed | or / or | 4.6 |
| Assamese | R020 | 5 × Livon Serum 100 ml | order placed | as / as | 5.7 |

## Frontend

| File | Passed | Failed |
|---|---:|---:|
| `client.test.ts` | 5 | 0 |
| `components.test.tsx` | 5 | 0 |
| `format.test.ts` | 6 | 0 |
| `speech.test.ts` | 5 | 0 |

## Browser walkthrough

`frontend/e2e/walkthrough.mjs` (`npm run e2e`) drives the installed Google Chrome headlessly through the console. It needs:
- a fresh database;
- the clock fixed at 20 Nov 2026 12:30;
- the **rule-based engine** (start the backend with `LLM_PROVIDER=rule_based`), because its scripted call expects fixed replies.

It covers:

- **Every page:** it opens all nine pages, the replenishment explanation drawer and the call-queue "Why?" panel.
- **One full call** from the queue (R024), typed as the retailer:
  1. Identity confirmed.
  2. 10 × Set Wet Hair Gel ordered.
  3. Cross-sell declined.
  4. Read-back given.
  5. "haan, confirm kar do", and the order is placed.
- **After the call:** Orders, Retailer 360, Exceptions (DNC and feedback tabs), Analytics, Settings, the call list, and Overview again with the activity counted.
- **Pass condition:** it fails on any browser console error or any API response ≥ 400. On the last run it found no problems and saved 19 screenshots to `frontend/e2e/screenshots/`.

The screenshots were also inspected by eye. That review found four layout problems, all fixed:
- a long rupee value overflowing its tile;
- clipped value labels on the money charts;
- real clock times on message bubbles next to the business time;
- a Retailer 360 crash, caused by rendering a summary object as text.

The crash also prompted a page-level error boundary.

## How to run each suite

| What | Command | Needs |
|---|---|---|
| Backend tests | `cd backend && uv run pytest` | nothing (temp databases, no keys) |
| Frontend tests | `cd frontend && npm test` and `npm run typecheck` | Node 20+ |
| Browser walkthrough | `cd frontend && npm run e2e` | backend and frontend running as in the README, Chrome installed |
| Live AI-engine check | `cd backend && uv run pytest -m llm` | `GEMINI_API_KEY` (or `ANTHROPIC_API_KEY` with `LLM_PROVIDER=anthropic`) in `.env`; may spend credit |
| Live Sarvam check | `cd backend && uv run pytest -m voice_live` | `SARVAM_API_KEY` in `.env` (spends credit) |
| This report | `cd backend && uv run python scripts/testing_report.py` | the above for the frontend row |

## Not verified (stated plainly)

- **Gemini (the default engine) has run live in every language, but not the full 19-scenario suite.**
  - **Automated:** `pytest -m llm` runs two live suites. One is a full Hinglish order with a weak "ok" that must not place it. The other is `tests/test_llm_live_languages.py`: a full order call in each of the 10 workbook languages plus English and Hinglish, in the language's own script. It asserts the greeting and read-back script and the exact product and quantity ordered. Results are in the testing report and `docs/language_check.json`.
  - **Voice:** `pytest -m voice_live` round-trips a sentence in every Sarvam language (speak, then transcribe without a language hint). It checks the detected language and script, and that Assamese speech output is refused cleanly.
  - **Played by hand on live Gemini:** a Hinglish order with a change after the read-back, a Tamil order, busy (callback), wrong number, discount demand, out of stock, do-not-call, and a request for a person. All ended in the right state.
  - **Problems found and fixed on the way:**
    - It added products the retailer never asked for. The gateway now refuses that (`NOT_REQUESTED_BY_RETAILER`).
    - A Tamil "place the order" was vetoed by the confirmation checker. Every workbook language now has "place / send the order" phrases.
    - It greeted an Odia retailer in Devanagari (once in Marathi) and used masculine Hindi forms. The prompt sets each language's script and a female voice, and a code check now refuses a reply in the wrong script and asks for one rewrite.
    - A Hinglish (typed, romanised) retailer got a read-back in Devanagari. The script check now holds romanised-Hindi speakers to Latin script, as the prompt says.
    - Google returned 503 on both models in one turn, so the turn failed. Overloads now get a third attempt (the main model again after a pause).
    - A Marathi "नको" (don't want) was not read as a no, and Hinglish product lines were detected as English. Both fixed and unit-tested.
  - **Not done:** running all 19 scenarios against live Gemini with assertions on backend state only. The scenario scripts assert rule-based wording in places.
  - **Final result:** all 12 language calls passed (10 workbook languages plus English and Hinglish).
  - **Response times:** the median per language was 4.6–19.5 s per turn, with spikes when Google reported overload. One turn in the whole run failed after all retries; the call recovered. The key is on Google's free tier.
- **Claude** is supported (`LLM_PROVIDER=anthropic`) and covered by the fake-client tests, but has never run live: the Anthropic account had no API credit.
- **The structured-output limits were read from a summary of Anthropic's documentation, not verbatim:** 20 strict tools, 24 optional parameters and 16 union-typed parameters per request. The engine sends 16 strict tools. If the API still rejects the schemas, it switches strict mode off and logs it (this path is tested).
- **Sarvam has been called live once.** `pytest -m voice_live` passed: a Hindi sentence was turned into speech, then transcribed back as Hindi, including in romanised `translit` mode.
  - **Still needed:** listening tests per language in the console.
  - **Unverified:** how Bulbul pronounces romanised Hindi from the rule-based engine.
  - **Known gaps:** Sarvam has no Assamese text-to-speech, and its speech recognition returns no transcript confidence.
- **Browser speech (no Sarvam key)** depends on the browser and the operating system. The headless walkthrough cannot exercise a microphone or audio output, so push-to-talk and spoken replies were not tested end to end in a browser. The logic around them is covered by unit tests: locale choice, confidence handling, recording format and audio decoding.
- **Not done:**
  - load or performance testing;
  - a formal accessibility audit (the UI uses labelled controls, text labels on status colours and a table view for every chart);
  - mobile layouts.
