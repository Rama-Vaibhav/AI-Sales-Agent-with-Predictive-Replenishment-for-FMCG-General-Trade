import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { CallView, DashboardRetailer, Message } from "../api/types";
import {
  cartJson, clockText, initials, isoMs, PHASE_TEXT, speechCode, spokenTurns, stageText, timingsOf, toolGroups, toolStatus,
  totalMs,
} from "../pages/agent/helpers";
import { jsonTokens } from "../pages/agent/JsonBlock";
import { ToolCalls, ToolCallsHeader } from "../pages/agent/ToolCalls";
import { Transcript } from "../pages/agent/Transcript";
import { ORB_MODES, orbModeFor, syntheticLevel } from "../pages/agent/VoiceOrb";
import { envelope, micLevel, rmsOfBytes } from "../voice/levels";

afterEach(cleanup); // vitest runs without globals here, so Testing Library does not clean up on its own

let seq = 0;
function msg(role: Message["role"], extra: Partial<Message> = {}): Message {
  seq += 1;
  return { id: seq, seq, role, text: role === "tool" ? null : `${role} ${seq}`, language: "hi", english_gloss: null,
    stt_confidence: null, tool_name: null, tool_args: null, tool_result: null, state_before: null, state_after: null,
    created_at: "2026-11-20T07:00:00Z", ...extra };
}

const messages: Message[] = [
  msg("agent", { tool_result: { timings: { llm_ms: 900, tts_ms: 3000 } } }),
  msg("retailer", { tool_result: { input: "voice", stt_language_code: "hi-IN", stt_language_probability: 0.97 } }),
  msg("tool", { tool_name: "verify_retailer_identity", tool_args: { answer: "CONFIRMED" }, tool_result: { ok: true },
    state_before: "RETAILER_VERIFICATION", state_after: "GREETING", tools_active_after: 20 }),
  msg("agent", { language: "en", tool_result: { timings: { stt_ms: 400, llm_ms: 1200, tts_ms: 2500 } } }),
  msg("retailer", { language: "en" }),
  msg("tool", { tool_name: "add_order_item", tool_result: { ok: false, error: "INSUFFICIENT_STOCK", message: "Only 13 available" },
    state_before: "PRODUCT_IDENTIFICATION", state_after: "PRODUCT_IDENTIFICATION" }),
  msg("agent", { language: "en", tool_result: { timings: { llm_ms: 800 } } }),
];

const call = {
  call_id: "c1", retailer_id: "R003", retailer_name: "Friends Provisions", state: "CALL_COMPLETED", outcome: "ORDER_PLACED",
  ended: true, verified: true, language_initial: "hi", language_current: "en", llm_provider: "gemini",
  voice_provider: "sarvam", mode_badge: "AI MODE (Gemini)", simulated: true, telephony_note: "", started_at: "",
  ended_at: null, business_started_at: null, allowed_tools: [],
  context_snapshot: { retailer: {}, distributor_id: "D001", business_date: "2026-11-20", inventory_basis: "",
    nba: null, replenishment_opportunities: [], cross_sell_candidate: null, frequent_products: [], open_items: {}, data_note: "" },
  session: {}, messages, transitions: [],
  drafts: [{ id: 7, status: "CONFIRMED", version: 3, last_summary_version: 3, total_inr: "1976.00", lines: [
    { sku_id: "P1", product: "Saffola Oats 500 g", quantity_units: 13, original_expression: "13 kar do",
      unit_price_inr: "152.00", line_total_inr: "1976.00" }] }],
  orders: [{ order_id: "ORD-1", draft_version: 3, confirmation_quote: "haan, confirm kar do", confirmed_at: "2026-11-20T10:00:00Z" }],
  data_note: "",
} as unknown as CallView;

describe("agent dashboard helpers", () => {
  it("numbers spoken turns and groups tool calls under the turn that caused them", () => {
    expect(spokenTurns(messages).map((t) => t.turn)).toEqual([0, 1, 2, 3, 4]);
    const g = toolGroups(messages);
    expect(g.map((x) => [x.turn, x.role, x.tools.length])).toEqual([[0, "agent", 0], [1, "retailer", 1], [2, "agent", 0],
      [3, "retailer", 1], [4, "agent", 0]]);
    expect(toolStatus(g[1].tools[0])).toBe("OK");
    expect(toolStatus(g[3].tools[0])).toBe("INSUFFICIENT_STOCK");
  });

  it("adds up the stage timings and shows speech codes", () => {
    expect(totalMs(timingsOf(messages[3]))).toBe(4100);
    expect(totalMs(timingsOf(messages[4]))).toBeNull();
    expect(speechCode("or")).toBe("od-IN");
    expect(speechCode("hi-Latn")).toBe("hi-IN (Latin)");
  });

  it("builds the order JSON with the confirmation and call metadata", () => {
    const j = cartJson(call, "15:00") as { total_units: number; order_value_inr: number;
      confirmation: { status: string; confirmation_utterance: string }; call_metadata: { tts_language: string } };
    expect(j.total_units).toBe(13);
    expect(j.order_value_inr).toBe(1976);
    expect(j.confirmation.status).toBe("CONFIRMED");
    expect(j.confirmation.confirmation_utterance).toBe("haan, confirm kar do");
    expect(j.call_metadata.tts_language).toBe("en-IN");
  });
});

describe("agent dashboard panels", () => {
  it("shows per-stage timings and how the retailer spoke", () => {
    render(<Transcript call={call} onReplay={() => {}} replayable working={null} />);
    expect(screen.getByText("STT 400 ms")).toBeInTheDocument();
    expect(screen.getByText("Σ 4,100 ms")).toBeInTheDocument();
    expect(screen.getByText("voice")).toBeInTheDocument();
    expect(screen.getAllByText("typed")).toHaveLength(1);
    expect(screen.getByText("heard hi-IN (0.97)")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Replay" })).toHaveLength(3);
    expect(screen.getByText("Agent · turn 0")).toBeInTheDocument();
  });

  it("marks the reply being spoken and shows work in progress in the chat", () => {
    const { rerender } = render(<Transcript call={call} onReplay={() => {}} replayable working={null} speakingId={7} />);
    expect(screen.getByText("speaking")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Replay" })).toHaveLength(2);
    rerender(<Transcript call={call} onReplay={() => {}} replayable={false}
      working={{ side: "agent", text: PHASE_TEXT.thinking }} />);
    expect(screen.getByRole("status")).toHaveTextContent("The agent is thinking…");
    expect(screen.queryByRole("button", { name: "Replay" })).toBeNull();
  });

  it("shows how to start when there is no call", () => {
    render(<Transcript call={null} onReplay={() => {}} replayable working={null} />);
    expect(screen.getByText("No call yet")).toBeInTheDocument();
  });

  it("lists tool calls with status, blocked count and the state change", () => {
    render(<><ToolCallsHeader call={call} /><ToolCalls call={call} /></>);
    expect(screen.getByText("2 calls · 1 blocked")).toBeInTheDocument();
    expect(screen.getByText("verify_retailer_identity")).toBeInTheDocument();
    expect(screen.getByText("INSUFFICIENT_STOCK")).toBeInTheDocument();
    expect(screen.getByText("Only 13 available")).toBeInTheDocument();
    expect(screen.getByText("20 tools active")).toBeInTheDocument();
  });

  it("opens a tool call's input and result on demand", () => {
    render(<ToolCalls call={call} />);
    const input = screen.getAllByRole("button", { name: "Input" })[0];
    expect(input).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(input);
    expect(input).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText('"CONFIRMED"')).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Result" })[1]);
    expect(screen.getByText('"Only 13 available"')).toBeInTheDocument();
  });
});

describe("voice stage", () => {
  it("maps every dashboard phase to one of the four orb states", () => {
    expect(orbModeFor(null)).toBe("idle");
    expect(orbModeFor("recording")).toBe("listening");
    expect(orbModeFor("listening")).toBe("listening");
    expect(orbModeFor("speaking")).toBe("speaking");
    expect(orbModeFor(null, true)).toBe("speaking");
    for (const p of ["starting", "transcribing", "thinking", "resetting", "clock", "ending"]) expect(orbModeFor(p)).toBe("processing");
  });

  it("keeps the orb's own motion within range", () => {
    for (const m of ORB_MODES) {
      for (let t = 0; t < 20; t += 0.37) {
        const v = syntheticLevel(m, t);
        expect(v).toBeGreaterThanOrEqual(0);
        expect(v).toBeLessThanOrEqual(1);
      }
    }
  });

  it("says what is happening and what to do next", () => {
    const r = { eligible: true, language_name: "Hindi" } as DashboardRetailer;
    expect(stageText(null, null, r, false).headline).toBe("Ready to call");
    expect(stageText(null, null, { ...r, eligible: false }, false).headline).toBe("Can't call this retailer now");
    expect(stageText(null, null, null, false).headline).toBe("Pick a retailer");
    expect(stageText("thinking", call, r, true)).toEqual({ headline: "Thinking", detail: PHASE_TEXT.thinking });
    expect(stageText(null, call, r, true)).toEqual({ headline: "Call ended", detail: "Order placed" });
    expect(stageText(null, { ...call, ended: false }, r, true).headline).toBe("Your turn");
  });

  it("formats avatars and call durations", () => {
    expect(initials("Balaji Mart")).toBe("BM");
    expect(initials("Friends")).toBe("FR");
    expect(initials("")).toBe("?");
    expect(clockText(65_000)).toBe("1:05");
    expect(clockText(3_725_000)).toBe("1:02:05");
    expect(isoMs("2026-12-10T10:00:00.123456+00:00")).toBe(Date.UTC(2026, 11, 10, 10, 0, 0, 123));
    expect(isoMs(null)).toBeNull();
  });
});

describe("audio levels for the orb", () => {
  it("measures loudness without touching the audio", () => {
    expect(rmsOfBytes(new Uint8Array([128, 128, 128]))).toBe(0);
    expect(rmsOfBytes(new Uint8Array([0, 255]))).toBeGreaterThan(0.99);
    expect(micLevel(0)).toBe(0);
    expect(micLevel(0.09)).toBeCloseTo(0.54, 2);
    expect(micLevel(1)).toBe(1);
  });

  it("scales a clip's envelope so its loud parts reach 1", () => {
    const samples = new Float32Array(4096);
    samples.fill(0.5, 0, 1024);
    samples.fill(0.1, 1024, 2048);
    const env = envelope(samples, 1024);
    expect(env).toHaveLength(4);
    expect(env[0]).toBeCloseTo(1);
    expect(env[1]).toBeCloseTo(0.2);
    expect(env[3]).toBe(0);
  });
});

describe("JSON view", () => {
  it("colours keys, strings, numbers and literals and keeps every character", () => {
    const text = JSON.stringify({ a: "x", n: -1.5, ok: true, z: null }, null, 2);
    const tokens = jsonTokens(text);
    const flat = tokens.map((t) => (typeof t === "string" ? t
      : String((t as { props: { children: string } }).props.children))).join("");
    expect(flat).toBe(text);
    expect(tokens.filter((t) => typeof t !== "string")).toHaveLength(8);
  });
});
