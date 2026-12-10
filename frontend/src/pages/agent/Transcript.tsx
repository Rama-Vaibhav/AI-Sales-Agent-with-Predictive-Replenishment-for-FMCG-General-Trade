/** Panel 1: the live transcript. One bubble per spoken turn, with its language and how long each stage took. */
import { useEffect, useRef } from "react";
import type { CallView, Message } from "../../api/types";
import { cx } from "../../components/ui";
import { ms, speechCode, spokenTurns, timingsOf, totalMs } from "./helpers";

export function Transcript({ call, onReplay, replayable, working }: {
  call: CallView | null; onReplay: (m: Message) => void; replayable: boolean; working: string | null }) {
  const bottom = useRef<HTMLDivElement>(null);
  const n = call?.messages.length ?? 0;
  useEffect(() => { bottom.current?.scrollIntoView?.({ behavior: "smooth", block: "end" }); }, [n, working]);
  if (!call) {
    return <p className="p-4 text-sm text-slate-500">Pick a retailer and press <b>Start Call</b>. The agent speaks first;
      then hold the mic button (or type) and answer as the shopkeeper.</p>;
  }
  return (
    <div className="space-y-3 p-3">
      {spokenTurns(call.messages).map(({ m, turn }) => (
        <Bubble key={m.id} m={m} turn={turn} onReplay={onReplay} replayable={replayable} />
      ))}
      {working && <div className="animate-pulse text-xs text-slate-500">{working}</div>}
      <div ref={bottom} />
    </div>
  );
}

function Bubble({ m, turn, onReplay, replayable }: { m: Message; turn: number; onReplay: (m: Message) => void;
  replayable: boolean }) {
  const agent = m.role === "agent";
  const meta = (m.tool_result ?? {}) as { input?: string; stt_language_code?: string | null;
    stt_language_probability?: number | null; template?: boolean; failed?: boolean; engine?: string;
    guard_trips?: unknown[] };
  const t = timingsOf(m);
  const replaced = agent && meta.engine && meta.engine !== "rule_based" && (meta.template || meta.failed);
  return (
    <div className={cx("flex", agent ? "justify-start" : "justify-end")}>
      <div className={cx("max-w-[92%] rounded-lg border px-3 py-2", agent
        ? "border-slate-200 bg-slate-50" : "border-emerald-200 bg-emerald-50")}>
        <div className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
          {agent ? "Agent" : "Retailer"} · turn {turn}
        </div>
        <div className="whitespace-pre-wrap text-sm text-slate-900">{m.text}</div>
        {m.english_gloss && m.english_gloss !== m.text && (
          <div className="mt-1 border-t border-slate-200 pt-1 text-xs italic text-slate-600">English: {m.english_gloss}</div>
        )}
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px]">
          <Chip tone="lang">{speechCode(m.language)}</Chip>
          {agent ? (
            <>
              <Chip title="Speech-to-text time for the retailer's words that led to this reply">STT {ms(t.stt_ms)}</Chip>
              <Chip title="Conversation engine: model calls, tool calls and checks">LLM {ms(t.llm_ms)}</Chip>
              <Chip title="Text-to-speech time for this reply">TTS {ms(t.tts_ms)}</Chip>
              <Chip title="Total of the stages above">Σ {ms(totalMs(t))}</Chip>
              {replayable && (
                <button type="button" onClick={() => onReplay(m)}
                  className="rounded border border-slate-300 bg-white px-1.5 py-0.5 text-slate-700 hover:bg-slate-100">▶ Replay</button>
              )}
              {replaced && <Chip tone="warn" title="A server check replaced the model's wording">safe wording
                {meta.guard_trips?.length ? ` (${meta.guard_trips.length} check${meta.guard_trips.length > 1 ? "s" : ""})` : ""}</Chip>}
            </>
          ) : (
            <>
              <Chip>{meta.input === "voice" ? "🎤 voice" : "⌨ typed"}</Chip>
              {meta.input === "voice" && meta.stt_language_code && (
                <Chip title="Language Sarvam detected, with its confidence in that language">heard {meta.stt_language_code}
                  {typeof meta.stt_language_probability === "number" ? ` (${meta.stt_language_probability.toFixed(2)})` : ""}</Chip>
              )}
              {m.stt_confidence !== null && <Chip>speech conf. {m.stt_confidence.toFixed(2)}</Chip>}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function Chip({ children, tone, title }: { children: React.ReactNode; tone?: "lang" | "warn"; title?: string }) {
  return (
    <span title={title} className={cx("rounded px-1.5 py-0.5 font-mono", tone === "lang" ? "bg-accent-50 text-accent-800"
      : tone === "warn" ? "bg-amber-50 text-amber-800" : "bg-white text-slate-600 ring-1 ring-inset ring-slate-200")}>
      {children}
    </span>
  );
}
