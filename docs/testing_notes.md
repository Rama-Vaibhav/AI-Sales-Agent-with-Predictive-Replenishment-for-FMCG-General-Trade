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
