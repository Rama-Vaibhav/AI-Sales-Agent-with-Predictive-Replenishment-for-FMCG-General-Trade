# INSTRUCTIONS: API keys and running the prototype

## 1. Where the keys go

There is exactly **one** file for keys: **`.env`**, in the project root folder. It is never committed (`.gitignore` excludes it). After cloning the repository, create it from the key-free template:

```bash
cp .env.example .env
```

All commands below run from the project root folder.

```
marico/
├── .env            ← PUT YOUR KEYS HERE (secret; never share or commit)
├── .env.example    ← template only; keep it key-free
├── INSTRUCTIONS.md ← this file
├── backend/
├── config/
├── docs/
└── Marico_Synthetic_Data.xlsx
```

`.env` is a hidden file (its name starts with a dot). To open it:

- **VS Code:** open the `marico` folder; `.env` appears in the file explorer.
- **Terminal:** `open -e .env` (opens it in TextEdit).

> **Paste the keys into `.env` yourself.** Please don't send them in chat: the app reads them straight from the file, so nobody else ever needs to see them.

## 2. Which keys and where to get them

`.env` is split into four sections. Only **Sections 1 and 2** hold keys.

### Section 1 · Conversational AI agent (LLM). Needed for AI mode
| Variable | What it is | Where to get it |
|---|---|---|
| `GEMINI_API_KEY` | Google Gemini API key (the default AI engine) | [Google AI Studio](https://aistudio.google.com) → sign in → **Get API key** → **Create API key**. A free tier exists; for steadier response times, link a billing account to the key's Google Cloud project |
| `ANTHROPIC_API_KEY` | Optional: Claude, if you set `LLM_PROVIDER=anthropic` | [platform.claude.com/settings/keys](https://platform.claude.com/settings/keys). Needs prepaid credits ($5 minimum) |

Paste the key after the `=` sign, with no quotes and no spaces:

```
GEMINI_API_KEY=xxxxxxxxxxxxxxxxxxxxxxxx
LLM_PROVIDER=gemini
```

If the key is blank, the app still runs in **RULE-BASED MODE**: English/Hinglish, fixed wording, limited understanding. The UI shows this clearly.

**Choosing the Gemini model.**
- `GEMINI_MODEL` defaults to `gemini-3.5-flash-lite`, the fastest model in our tests.
- `GEMINI_FALLBACK_MODEL` (`gemini-3.1-flash-lite`) is tried once when Google reports the main model overloaded.
- `GEMINI_THINKING_LEVEL=minimal` is faster but reasons less; `low` is the default.

### Section 2 · Voice (speech-to-text + text-to-speech). Optional
| Variable | What it is | Where to get it |
|---|---|---|
| `SARVAM_API_KEY` | Sarvam AI API subscription key. Speech recognition covers all 10 workbook languages + English. Spoken replies cover all of them except Assamese (Assamese replies are shown as text) | [sarvam.ai](https://www.sarvam.ai) → sign in to the dashboard → **API Keys** → create a key |

```
SARVAM_API_KEY=xxxxxxxxxxxxxxxxxxxxxxxx
```

If you leave it blank, the app uses Chrome's built-in speech, which needs no key but probably doesn't support Odia or Assamese, with typed text as the fallback.

### Sections 3 and 4: leave as they are
These are settings, not secrets, and the defaults work. **No telephony key is needed**, because all calls are simulated in the browser.

## 3. Rules for editing `.env`
- One `KEY=value` per line, with **no quotes** and **no spaces** around `=`.
- Don't rename or delete variable names. Just fill in the value after `=`.
- Restart the backend after changing `.env`; it is read at start-up.

## 4. Check that the keys are picked up
From the `backend` folder:

```bash
cd backend
uv run python -m app.cli providers
```

When a key is picked up correctly you'll see `"effective": "gemini"` / `"effective": "sarvam"` and `"key_present": true`. The command never prints the key itself.

## 5. Start the app (one command)
From the project root folder:

```bash
./start.sh
```

It installs dependencies on the first run, stops any copy of the app still running from an earlier start, starts the backend (port 8000), waits until it is ready, then starts the live agent dashboard. Open <http://localhost:5173> in Chrome and allow the microphone. **Ctrl+C** stops both.

To start the two parts by hand instead (for example on Windows), use 5a and 5b.

## 5a. Run the backend by hand
```bash
cd backend
uv sync                                   # first time only: installs dependencies
uv run uvicorn app.main:create_app --factory --reload --port 8000
```

- API docs: <http://localhost:8000/docs>
- Health check: <http://localhost:8000/api/health>

The workbook is loaded automatically on first start.

**Useful commands** (all run from `backend/`):

```bash
uv run pytest                                 # run all tests
uv run python -m app.cli report               # regenerate docs/data_validation_report.md
uv run python -m app.cli init-db --reset      # wipe the local database (deletes demo calls/orders)
```

## 5b. Run the live agent dashboard and console (frontend)
In a second terminal, with the backend running:

```bash
cd frontend
npm install                                # first time only
npm run dev                                # opens the live agent dashboard on http://localhost:5173
```

The console calls the API through the dev server (`/api` is proxied to port 8000), so no extra setup is needed.

If `npm run dev` stops with **Found another Vite dev process for this project**, the dashboard is already running in another terminal: use that one, or stop it there with Ctrl+C first. `./start.sh` stops old copies for you.

```bash
npm test            # unit tests
npm run typecheck   # TypeScript check
npm run build       # production build into dist/
npm run e2e         # scripted browser walkthrough (see README: needs a fresh database and Chrome)
npm run e2e:agent   # scripted check of the live agent dashboard (same needs)
```

## 6. Security checklist
- `.env` is listed in `.gitignore`, so it won't be committed.
- File permissions are set to owner-only (`chmod 600`).
- If a key is ever exposed (pasted in chat, committed, screenshotted), revoke it in the provider's dashboard and create a new one.
- The app never logs or returns key values. `/api/health` and `/api/system/providers` show only `key_present: true/false`.
