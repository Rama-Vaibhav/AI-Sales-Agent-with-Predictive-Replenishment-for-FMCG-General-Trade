/** Small pure helpers for the live agent dashboard (kept apart so they can be unit-tested). */
import type { CallView, DashboardRetailer, Message, Timings } from "../../api/types";
import { humanize } from "../../lib/format";

/** What the dashboard is doing right now (null: waiting for the operator). */
export type Phase = null | "starting" | "recording" | "listening" | "transcribing" | "thinking" | "speaking" | "resetting"
  | "clock" | "ending";

export const PHASE_TEXT: Record<Exclude<Phase, null>, string> = {
  starting: "Dialling (simulated)… the agent is preparing its opening line",
  recording: "Recording… release the button (or click it again) to send",
  listening: "Listening with the browser's speech recognition…",
  transcribing: "Sarvam is transcribing, then the agent replies…",
  thinking: "The agent is thinking…",
  speaking: "The agent is speaking… (press the mic to interrupt)",
  resetting: "Ending the call and clearing this retailer's test activity…",
  clock: "Moving the simulated clock and recomputing the call queue…",
  ending: "Hanging up…",
};

const PHASE_TITLE: Record<Exclude<Phase, null>, string> = {
  starting: "Connecting", recording: "Listening", listening: "Listening", transcribing: "Transcribing",
  thinking: "Thinking", speaking: "Speaking", resetting: "Resetting", clock: "Moving the clock", ending: "Hanging up",
};

/** The headline on the voice stage and the line under it. */
export function stageText(phase: Phase, call: CallView | null, retailer: DashboardRetailer | null, micOk: boolean,
  browserSpeaking = false): { headline: string; detail: string } {
  if (phase) return { headline: PHASE_TITLE[phase], detail: PHASE_TEXT[phase] };
  if (browserSpeaking) return { headline: "Speaking", detail: "The agent is speaking with the browser's voice." };
  if (!call) {
    if (!retailer) return { headline: "Pick a retailer", detail: "Choose one in the bar above, or a quick pick." };
    return retailer.eligible
      ? { headline: "Ready to call", detail: `Press Start Call. The agent speaks first, in ${retailer.language_name}.` }
      : { headline: "Can't call this retailer now", detail: "The reasons are shown next to the retailer's name above." };
  }
  if (call.ended) return { headline: "Call ended", detail: call.outcome ? humanize(call.outcome) : "The call has ended." };
  return { headline: "Your turn", detail: micOk ? "Hold the mic and answer as the shopkeeper, or type a reply."
    : "Type the retailer's reply in the box under the transcript." };
}

/** "Balaji Mart" -> "BM", for the avatar. */
export function initials(name: string | null | undefined): string {
  const words = (name ?? "").replace(/[^\p{L}\p{N}\s]/gu, " ").trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "?";
  return (words.length === 1 ? words[0].slice(0, 2) : `${words[0][0]}${words[1][0]}`).toUpperCase();
}

/** Milliseconds since the epoch for a server timestamp (which may carry microseconds), or null. */
export function isoMs(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const t = Date.parse(iso.replace(/(\.\d{3})\d+/, "$1"));
  return Number.isNaN(t) ? null : t;
}

/** A duration as "m:ss", or "h:mm:ss" past an hour. */
export function clockText(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
}

/** Internal language code -> the Sarvam / BCP-47 code shown on each turn (Odia is od-IN at Sarvam). */
export const SPEECH_CODE: Record<string, string> = {
  en: "en-IN", hi: "hi-IN", "hi-Latn": "hi-IN", mr: "mr-IN", ta: "ta-IN", te: "te-IN", kn: "kn-IN", ml: "ml-IN",
  bn: "bn-IN", as: "as-IN", gu: "gu-IN", or: "od-IN",
};

export function speechCode(lang: string | null | undefined): string {
  if (!lang) return "–";
  return lang === "hi-Latn" ? "hi-IN (Latin)" : SPEECH_CODE[lang] ?? lang;
}

/** STT language choices: auto-detect, or force one language. */
export const STT_CHOICES: { value: string; label: string }[] = [
  { value: "unknown", label: "Auto-detect" },
  { value: "hi-IN", label: "Hindi" }, { value: "en-IN", label: "English" }, { value: "mr-IN", label: "Marathi" },
  { value: "ta-IN", label: "Tamil" }, { value: "te-IN", label: "Telugu" }, { value: "kn-IN", label: "Kannada" },
  { value: "ml-IN", label: "Malayalam" }, { value: "bn-IN", label: "Bengali" }, { value: "gu-IN", label: "Gujarati" },
  { value: "od-IN", label: "Odia" }, { value: "as-IN", label: "Assamese" },
];

/** The spoken turns (agent and retailer), numbered from 0 like the transcript. */
export function spokenTurns(messages: Message[]): { m: Message; turn: number }[] {
  let turn = 0;
  return messages.filter((m) => m.role === "agent" || m.role === "retailer").map((m) => ({ m, turn: turn++ }));
}

export function timingsOf(m: Message): Timings {
  return ((m.tool_result as { timings?: Timings } | null)?.timings) ?? {};
}

export function totalMs(t: Timings): number | null {
  const parts = [t.stt_ms, t.llm_ms, t.tts_ms].filter((x): x is number => typeof x === "number");
  return parts.length ? parts.reduce((a, b) => a + b, 0) : null;
}

export function ms(v: number | null | undefined): string {
  return typeof v === "number" ? `${v.toLocaleString("en-IN")} ms` : "–";
}

/** Tool calls grouped under the spoken turn that triggered them. */
export interface TurnGroup { turn: number; role: "agent" | "retailer"; tools: Message[] }

export function toolGroups(messages: Message[]): TurnGroup[] {
  const groups: TurnGroup[] = [];
  let turn = 0;
  for (const m of messages) {
    if (m.role === "agent" || m.role === "retailer") {
      groups.push({ turn: turn++, role: m.role, tools: [] });
    } else if (m.role === "tool") {
      if (!groups.length) groups.push({ turn: 0, role: "agent", tools: [] });
      groups[groups.length - 1].tools.push(m);
    }
  }
  return groups;
}

export function toolOk(m: Message): boolean {
  return (m.tool_result as { ok?: boolean } | null)?.ok !== false;
}

export function toolStatus(m: Message): string {
  const r = (m.tool_result ?? {}) as { ok?: boolean; error?: string };
  return r.ok === false ? String(r.error ?? "ERROR") : "OK";
}

/** What the order panel shows as JSON: the cart, the confirmation and the call metadata. */
export function cartJson(call: CallView, simulatedTime: string | null): Record<string, unknown> {
  const draft = call.drafts.length ? call.drafts[call.drafts.length - 1] : null;
  const order = call.orders.length ? call.orders[call.orders.length - 1] : null;
  const lines = draft?.lines ?? [];
  const units = lines.reduce((a, l) => a + l.quantity_units, 0);
  return {
    retailer_id: call.retailer_id,
    distributor_id: call.context_snapshot.distributor_id,
    draft: draft ? { id: draft.id, version: draft.version, status: draft.status,
      read_back_version: draft.last_summary_version } : null,
    lines: lines.map((l) => ({
      sku_id: l.sku_id, product: l.product, quantity_units: l.quantity_units,
      unit_price_inr: Number(l.unit_price_inr), line_total_inr: Number(l.line_total_inr),
      retailer_said: l.original_expression,
    })),
    total_units: units,
    order_value_inr: draft ? Number(draft.total_inr) : 0,
    confirmation: order ? {
      status: "CONFIRMED", order_id: order.order_id, confirmation_utterance: order.confirmation_quote,
      draft_version: order.draft_version, confirmed_at: order.confirmed_at,
    } : {
      status: draft?.status === "ABANDONED" ? "ABANDONED"
        : draft && draft.last_summary_version === draft.version ? "AWAITING_YES" : draft ? "NOT_READ_BACK" : "NO_ORDER",
    },
    call_metadata: {
      simulated_call_time: simulatedTime,
      preferred_language: call.language_initial,
      current_language: call.language_current,
      tts_language: speechCode(call.language_current),
      engine: call.llm_provider,
      state: call.state,
      outcome: call.outcome,
    },
  };
}
