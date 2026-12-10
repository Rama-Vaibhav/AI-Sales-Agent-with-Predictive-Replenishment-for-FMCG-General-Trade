/** The live transcript as a chat: one bubble per spoken turn, with its language and how long each stage took.
 * While something is under way it shows it in place: the retailer being recorded or transcribed, the agent
 * composing its reply, or a system step such as a reset. */
import { useEffect, useRef, type ReactNode } from "react";
import type { CallView, Message, Timings } from "../../api/types";
import { IconKeyboard, IconMic, IconPlay, IconSparkles } from "../../components/icons";
import { cx } from "../../components/ui";
import { initials, ms, speechCode, spokenTurns, timingsOf, totalMs } from "./helpers";

/** Something under way, shown at the end of the transcript. */
export interface Pending { side: "agent" | "retailer" | "system"; text: string }

/** Scroll the box the transcript sits in to its end, and only that box: scrollIntoView would also scroll the
 * page around it, which on a phone pulls the mic button away while the retailer is talking. A long way off,
 * or with reduced motion, it jumps rather than glides, so fast turns never leave it stopped halfway. */
function scrollToEnd(end: HTMLElement | null) {
  let box = end?.parentElement ?? null;
  while (box && !/(auto|scroll)/.test(getComputedStyle(box).overflowY)) box = box.parentElement;
  if (!box) return;
  const far = box.scrollHeight - box.clientHeight - box.scrollTop > box.clientHeight;
  const calm = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  box.scrollTo?.({ top: box.scrollHeight, behavior: far || calm ? "auto" : "smooth" });
}

export function Transcript({ call, onReplay, replayable, working, speakingId = null }: {
  call: CallView | null; onReplay: (m: Message) => void; replayable: boolean; working: Pending | null;
  /** the agent message being played aloud now */
  speakingId?: number | null }) {
  const bottom = useRef<HTMLDivElement>(null);
  const n = call?.messages.length ?? 0;
  useEffect(() => { scrollToEnd(bottom.current); }, [n, working?.text]);
  if (!call) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-4 px-8 py-12 text-center">
        <span aria-hidden className="relative grid size-16 place-items-center">
          <span className="absolute inset-0 rounded-full bg-gradient-to-br from-accent-500 via-violet-500 to-cyan-400 opacity-30 blur-xl" />
          <span className="relative grid size-12 place-items-center rounded-full bg-gradient-to-br from-accent-500 via-violet-500 to-cyan-400 text-white shadow-lg shadow-accent-500/30">
            <IconSparkles size={20} />
          </span>
        </span>
        <div>
          <p className="text-sm font-semibold text-slate-800">No call yet</p>
          <p className="mt-1 max-w-sm text-sm leading-relaxed text-slate-500">Pick a retailer and press <b className="font-semibold text-slate-700">Start Call</b>.
            The agent speaks first; then hold the mic (or type) and answer as the shopkeeper.</p>
        </div>
      </div>
    );
  }
  const who = initials(call.retailer_name);
  return (
    <div className="space-y-5 px-4 py-5">
      {spokenTurns(call.messages).map(({ m, turn }) => (
        <Bubble key={m.id} m={m} turn={turn} who={who} onReplay={onReplay} replayable={replayable}
          speaking={speakingId === m.id} />
      ))}
      {working && <PendingRow p={working} who={who} />}
      <div ref={bottom} />
    </div>
  );
}

function Avatar({ agent, who }: { agent: boolean; who: string }) {
  return agent ? (
    <span aria-hidden className="mt-[22px] grid size-8 shrink-0 place-items-center rounded-full bg-gradient-to-br from-accent-500 via-violet-500 to-cyan-400 text-white shadow-md shadow-accent-500/25">
      <IconSparkles size={15} />
    </span>
  ) : (
    <span aria-hidden className="mt-[22px] grid size-8 shrink-0 place-items-center rounded-full bg-white text-[11px] font-semibold text-slate-600 ring-1 ring-slate-200 shadow-sm">
      {who}
    </span>
  );
}

function Bubble({ m, turn, who, onReplay, replayable, speaking }: { m: Message; turn: number; who: string;
  onReplay: (m: Message) => void; replayable: boolean; speaking: boolean }) {
  const agent = m.role === "agent";
  const meta = (m.tool_result ?? {}) as { input?: string; stt_language_code?: string | null;
    stt_language_probability?: number | null; template?: boolean; failed?: boolean; engine?: string;
    guard_trips?: unknown[] };
  const t = timingsOf(m);
  const replaced = agent && meta.engine && meta.engine !== "rule_based" && (meta.template || meta.failed);
  return (
    <div className={cx("flex animate-fade-up items-start gap-2.5", !agent && "flex-row-reverse")}>
      <Avatar agent={agent} who={who} />
      <div className={cx("flex min-w-0 max-w-[85%] flex-col", agent ? "items-start" : "items-end")}>
        <div className="mb-1 px-1 text-[11px] font-medium text-slate-400">{agent ? "Agent" : "Retailer"} · turn {turn}</div>
        <div className={cx("rounded-2xl px-4 py-2.5 text-[14px] leading-relaxed transition-shadow duration-300", agent
          ? "rounded-tl-md bg-white text-slate-800 shadow-sm ring-1 ring-slate-200/80"
          : "rounded-tr-md bg-gradient-to-br from-accent-600 to-violet-600 text-white shadow-md shadow-accent-600/20",
        speaking && "ring-2 ring-sky-300 shadow-lg shadow-sky-200/60")}>
          <p className="whitespace-pre-wrap break-words">{m.text}</p>
          {m.english_gloss && m.english_gloss !== m.text && (
            <p className={cx("mt-2 border-t pt-2 text-[12.5px] italic leading-relaxed",
              agent ? "border-slate-100 text-slate-500" : "border-white/20 text-white/80")}>English: {m.english_gloss}</p>
          )}
        </div>
        <div className={cx("mt-1.5 flex flex-wrap items-center gap-1.5 px-1 text-[11px]", !agent && "justify-end")}>
          <Chip tone="lang">{speechCode(m.language)}</Chip>
          {agent ? (
            <>
              <Timing t={t} />
              {speaking && <span className="inline-flex items-center gap-1 font-medium text-sky-600"><Bars /> speaking</span>}
              {replayable && !speaking && (
                <button type="button" onClick={() => onReplay(m)}
                  className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 font-medium text-slate-500 transition hover:bg-slate-100 hover:text-slate-800">
                  <IconPlay size={10} /> Replay</button>
              )}
              {replaced && <Chip tone="warn" title="A server check replaced the model's wording">safe wording
                {meta.guard_trips?.length ? ` (${meta.guard_trips.length} check${meta.guard_trips.length > 1 ? "s" : ""})` : ""}</Chip>}
            </>
          ) : (
            <>
              <Chip>{meta.input === "voice" ? <IconMic size={11} /> : <IconKeyboard size={11} />}
                {meta.input === "voice" ? "voice" : "typed"}</Chip>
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

const STAGES: { key: keyof Timings; label: string; dot: string; bar: string; title: string }[] = [
  { key: "stt_ms", label: "STT", dot: "bg-emerald-400", bar: "bg-emerald-400",
    title: "Speech-to-text time for the retailer's words that led to this reply" },
  { key: "llm_ms", label: "LLM", dot: "bg-violet-400", bar: "bg-violet-400",
    title: "Conversation engine: model calls, tool calls and checks" },
  { key: "tts_ms", label: "TTS", dot: "bg-sky-400", bar: "bg-sky-400", title: "Text-to-speech time for this reply" },
];

/** STT / LLM / TTS times as one segmented chip, with a small bar showing where the time went. */
function Timing({ t }: { t: Timings }) {
  const total = totalMs(t);
  return (
    <span className="inline-flex items-center gap-1.5">
      {total ? (
        <span aria-hidden className="flex h-1.5 w-12 overflow-hidden rounded-full bg-slate-100">
          {STAGES.map((s) => typeof t[s.key] === "number" && (t[s.key] as number) > 0 && (
            <span key={s.key} className={s.bar} style={{ width: `${((t[s.key] as number) / total) * 100}%` }} />
          ))}
        </span>
      ) : null}
      <span className="inline-flex items-center divide-x divide-slate-200 overflow-hidden rounded-md bg-white font-mono text-slate-600 ring-1 ring-inset ring-slate-200">
        {STAGES.map((s) => (
          <span key={s.key} title={s.title} className="inline-flex items-center gap-1 whitespace-nowrap px-1.5 py-0.5">
            <span aria-hidden className={cx("size-1.5 rounded-full", typeof t[s.key] === "number" ? s.dot : "bg-slate-200")} />
            {s.label} {ms(t[s.key])}
          </span>
        ))}
        <span title="Total of the stages above" className="whitespace-nowrap px-1.5 py-0.5 font-semibold text-slate-800">Σ {ms(totalMs(t))}</span>
      </span>
    </span>
  );
}

function Chip({ children, tone, title }: { children: ReactNode; tone?: "lang" | "warn"; title?: string }) {
  return (
    <span title={title} className={cx("inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 font-mono",
      tone === "lang" ? "bg-accent-50 text-accent-700 ring-1 ring-inset ring-accent-100"
        : tone === "warn" ? "bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-200"
          : "bg-white text-slate-600 ring-1 ring-inset ring-slate-200")}>
      {children}
    </span>
  );
}

/** A small animated equaliser. */
function Bars({ className }: { className?: string }) {
  return (
    <span aria-hidden className={cx("inline-flex h-3 items-end gap-[2px]", className)}>
      {[0, 0.2, 0.4, 0.1].map((d, i) => (
        <span key={i} className="h-full w-[2px] origin-bottom animate-bars rounded-full bg-current" style={{ animationDelay: `${d}s` }} />
      ))}
    </span>
  );
}

function PendingRow({ p, who }: { p: Pending; who: string }) {
  if (p.side === "system") {
    return (
      <div className="flex animate-fade-up justify-center" role="status">
        <span className="inline-flex items-center gap-2 rounded-full bg-slate-100 px-3 py-1 text-[11px] text-slate-500 ring-1 ring-slate-200">
          <span aria-hidden className="size-1.5 animate-pulse rounded-full bg-slate-400" />{p.text}
        </span>
      </div>
    );
  }
  const agent = p.side === "agent";
  return (
    <div className={cx("flex animate-fade-up items-start gap-2.5", !agent && "flex-row-reverse")} role="status">
      <Avatar agent={agent} who={who} />
      <div className={cx("flex min-w-0 max-w-[85%] flex-col", agent ? "items-start" : "items-end")}>
        <div className="mb-1 px-1 text-[11px] font-medium text-slate-400">{agent ? "Agent" : "Retailer"}</div>
        <div className={cx("flex items-center gap-2.5 rounded-2xl px-4 py-3 text-[13px]", agent
          ? "rounded-tl-md bg-white text-slate-500 shadow-sm ring-1 ring-slate-200/80"
          : "rounded-tr-md border border-dashed border-emerald-300 bg-emerald-50 text-emerald-800")}>
          {agent ? (
            <span aria-hidden className="flex gap-1">
              {[0, 0.15, 0.3].map((d) => <span key={d} className="size-1.5 animate-typing rounded-full bg-violet-400" style={{ animationDelay: `${d}s` }} />)}
            </span>
          ) : <Bars className="text-emerald-500" />}
          <span>{p.text}</span>
        </div>
      </div>
    </div>
  );
}
