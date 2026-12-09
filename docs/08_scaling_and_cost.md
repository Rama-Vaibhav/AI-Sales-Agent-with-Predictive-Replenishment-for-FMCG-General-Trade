# 08 · Production scaling roadmap and cost model

**Target:** 5 lakh call attempts a day across India, in 10 languages. **Today:** a modular monolith on SQLite that simulates calls in the browser. This document covers what changes between the two, the load to design for, and what each call costs. The assumptions (B01–B07) are in doc 07.

## 1. Peak load

**Little's law:** concurrent channels = attempt rate × average holding time.
- A connected call holds a channel for about 180 s (B02). An unanswered attempt rings for about 30 s.
- At a 60% connect rate the average holding time is 0.6 × 180 + 0.4 × 30 = **120 s per attempt**.

If 5 lakh attempts followed the retailers' preferred windows from the workbook exactly (B03):

| Window | Attempts | Attempts / s | Concurrent channels |
|---|---:|---:|---:|
| 10:00–12:00 | 60,000 | 8.3 | 1,000 |
| 12:00–14:00 | 1,45,000 | 20.1 | 2,417 |
| 15:00–17:00 | 95,000 | 13.2 | 1,583 |
| **17:00–19:00** | **2,00,000** | **27.8** | **3,333** |

- **A flat load** over 9 hours would be 15.4 attempts/s and about 1,850 channels.
- **The evening window nearly doubles that.** A pacing dialler that caps any window at 1.5× the average rate brings the peak down to about 2,780 channels. The NBA engine can do this by bringing forward the retailers who are not tied to the evening, since their windows open earlier.
- **Peak LLM load** works out as follows:
  - about 3,000 connected calls at once;
  - one model request every ~12 s per call, so about **250 requests/s**;
  - at ~500 output tokens per request, about **125,000 output tokens/s (7.5M per minute)**;
  - several times that in cached input.

  That is far above default API rate limits, so it needs negotiated capacity or a provider-side reservation before scale-up.
- **Speech at the evening peak:** about 3,000 streaming recognition sessions, and on the order of 250 speech-synthesis requests per second.

## 2. Target architecture

The prototype's module boundaries (ingestion, intelligence, NBA, conversation, orders, voice) become deployable services. The rules don't change:
- the state machine;
- the tool gateway;
- the guards;
- the confirmation protocol;
- the order transaction.

| Concern | Prototype | Production |
|---|---|---|
| Telephony | Simulated in the browser | CPaaS or SIP trunks (e.g. Exotel, Plivo, Twilio) with real-time media streams to a voice gateway; call recording with disclosure |
| Dialling | Operator presses "Start simulated call" | **Pacing dialler** fed by the NBA queue. It respects calling windows, contact limits, callbacks and do-not-call, and smooths the evening peak |
| Conversation | One process, per-call lock | Stateless conversation workers. Session state and per-call locks in Redis; transcripts in Postgres; autoscaled on active calls |
| Speech | Request/response Sarvam, or the browser | Streaming speech recognition and synthesis with voice-activity detection and barge-in; per-language capacity planning |
| LLM | One model, direct API calls | Choice of model per call type (validated by the scenario evaluation), prompt caching, retry with backoff, a circuit breaker to fall back to the rule-based engine, negotiated rate limits |
| Database | SQLite | PostgreSQL (orders and the ledger stay strictly transactional) with read replicas for analytics; partitioned transcripts |
| Events | In-process refresh after an order | Kafka or a managed queue: `order.confirmed`, `inventory.updated`, `call.ended`, `dnc.changed`. Idempotent consumers and dead-letter queues |
| Intelligence | Recomputed on demand | Nightly batch for every retailer × SKU pair, plus event-driven incremental updates (order confirmed, stock refreshed), prediction expiry and stale-data alarms |
| Inventory | Workbook snapshot plus an order ledger | Distributor DMS feeds (several a day), with ATP reservations held during a call and released on timeout |

## 3. Compliance and trust (subject to legal review)

- **Consent and do-not-call:**
  - scrub against the national do-not-call registry (TRAI NCPR) as well as our own registry;
  - honour opt-outs immediately; the prototype already does this mid-call;
  - commercial calling hours under TRAI rules are 09:00–21:00, and the retailers' windows sit inside them.
- **AI disclosure** at the start of every call (already in place). Human handover on request.
- **Data protection (DPDP Act 2023):**
  - minimise personal data: the model never sees a contact token or a phone number, and the retailer is bound by the server;
  - set retention for transcripts and recordings;
  - send PII through the gateway only.
- **Evidence:** every order keeps the confirmation quote, the draft version it confirms and the message ID. The audit log is append-only.

## 4. Reliability and operations

- **Observability:** a trace per call and per turn (model rounds, tool calls, guard trips, latency per stage); dashboards for connect rate, verification rate, conversion, escalations and the cost per call.
- **Quality:** sample transcripts each day per language for human review; run the scenario suite as an evaluation on every prompt or model change; alert on spikes in guard trips or template fallbacks.
- **Degraded modes:**
  - LLM down: the rule-based engine takes over for Hindi and English, and other languages get a callback;
  - speech down: a callback;
  - inventory stale: the agent discloses this, and the distributor confirms before dispatch.
- **Disaster recovery:** Postgres point-in-time recovery; replayable event log; multi-zone workers.

## 5. Rollout

| Stage | Scale | Gate to the next stage |
|---|---|---|
| A. Pilot | 1–2 distributors, 1–5K calls/day, Hindi and one southern language | Live-Claude scenario suite green; control-group design agreed; complaint and opt-out rates within guardrails |
| B. Region | 50K calls/day, 4–5 languages | Measured uplift against the control group; cost per incremental order within target; per-language quality sign-off |
| C. National | 5 lakh calls/day, 10 languages | Capacity contracts (telephony, speech, LLM); pacing dialler proven at the evening peak; DR drill passed |

## 6. Cost model

### Unit prices (B04)

| Item | Price used | Source |
|---|---|---|
| Gemini 3.5 Flash-Lite (default engine) | $0.30 input / $2.50 output (thinking included) per million tokens; cached input $0.03. Fallback Gemini 3.1 Flash-Lite: $0.25 / $1.50 | Google Gemini API pricing page ([pricing](https://ai.google.dev/gemini-api/docs/pricing)), read 10 Dec 2026 |
| Claude Opus 5.5 | $4 input / $20 output per million tokens; cache reads $0.20; 5-minute cache writes taken as 1.25× input ($5) | Anthropic model reference at the time of writing ([pricing](https://www.anthropic.com/pricing)) |
| Claude Sonnet 5.5 | $2 / $10; cache reads $0.10 | same |
| Claude Haiku 5.5 | $0.10 / $0.50 (prompts up to 100K tokens); cache reads conservatively priced at full input | same |
| Sarvam speech-to-text | ₹30 per audio hour | Third-party reports, Sept 2026 ([convo360](https://convo360.ai/blog/sarvam-ai-pricing-india/), [PriceTimeline](https://pricetimeline.com/data/price/sarvam-ai)); confirm on Sarvam's official pricing page |
| Sarvam text-to-speech (Bulbul v3) | ₹30 per 10,000 characters | same |
| Outbound telephony, India | ₹0.80–1.50 per minute | [Exotel blog](https://exotel.com/blog/migrate-twilio-to-exotel-voice-ai-india/), [Edesy 2026 comparison](https://edesy.in/blog/twilio-vs-exotel-india-cost-comparison-2026); the actual rate depends on the contract |

### Per connected call (2–4 minutes)

- **AI engine, Gemini (measured, B08):**
  - A live order call used 126K input tokens (29K served from cache) and 1.5K output tokens, which is $0.034, about ₹3.0, at list price.
  - A long call is taken as twice that, ₹5.9.
  - Most of the input is the system prompt and the 27 tool declarations, resent on every model request. A larger share of cache hits is the main way to cut this further.
- **AI engine, Claude (estimated, B07):** 12–20 model rounds per call, about 6–9K cached and about 1K new input tokens per round, and 300–700 output tokens per round.
  - These sizes come from the prototype: the system prompt plus tool schemas are about 15K characters, and a short ordering call builds about 22K characters of transcript and tool results.
  - The output tokens are a guess at effort `low`, to be replaced with measured usage. The engine already records token usage on every agent message, so a pilot can do this.
- **Speech-to-text:** 2–4 minutes of retailer audio = ₹1–2.
- **Text-to-speech:** 1,000–2,000 characters of agent speech = ₹3–6. A short scripted ordering call measured 1,033 characters.
- **Telephony:** 2–4 minutes = ₹1.6–6. Unanswered attempts are assumed unbilled.

| Model | LLM | Speech + telephony | **Total per connected call** | Per day at 3 lakh connected calls |
|---|---:|---:|---:|---:|
| **Gemini 3.5 Flash-Lite (default)** | **₹3.0–5.9** | ₹5.6–14.0 | **₹8.6–19.9** | ₹26 lakh – ₹60 lakh |
| Claude Opus 5.5 | ₹12.9–36.6 | ₹5.6–14.0 | **₹18.5–50.6** | ₹55 lakh – ₹1.52 crore |
| Claude Sonnet 5.5 | ₹6.4–18.3 | ₹5.6–14.0 | **₹12.0–32.3** | ₹36 lakh – ₹97 lakh |
| Claude Haiku 5.5 | ₹0.9–2.4 | ₹5.6–14.0 | **₹6.5–16.4** | ₹20 lakh – ₹49 lakh |

Per confirmed order = per connected call ÷ conversion. At 25% conversion that is ₹34–80 on Gemini Flash-Lite, ₹74–202 on Opus, ₹48–129 on Sonnet and ₹26–66 on Haiku.

### Cost levers, largest first

1. **Choose the model per call or per turn.** A smaller model handles routine turns, and the larger one handles ambiguity, complaints and read-back edge cases. This is only allowed after the scenario suite passes for each model.
2. **Keep the tool list stable across turns** so the cached prefix (system prompt plus tools) stays valid. The prototype keeps it fixed for this reason and puts per-turn state in a system message.
3. **Shorter calls:** most of the cost is in minutes and rounds. A precise opening ("you usually take X; how is your stock?") cuts discovery time.
4. **Negotiated telephony and speech rates at volume.** The rates above are list or reported prices.
5. **Avoid wasted dials:** the NBA's contact limits, calling windows and "no action" decisions remove calls that would not convert. Skipped retailers cost nothing.
