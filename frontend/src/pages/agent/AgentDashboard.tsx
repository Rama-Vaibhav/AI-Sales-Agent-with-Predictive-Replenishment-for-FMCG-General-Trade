/** Live agent dashboard: one screen to run and watch a simulated call end to end.
 *
 *  top bar    pick a retailer, set the simulated time, start the call, end & reset, voice output on/off
 *  panel 1    live transcript with per-turn STT / LLM / TTS timings, hold-to-speak, typing, scenario hints
 *  panel 2    every tool call the agent made, grouped by turn, with input, result and state changes
 *  panel 3    session state: identity, privacy gate, order status, tools, language, voice, pre-call brief, audit
 *  panel 4    the cart and the order JSON
 *
 * The browser only records and plays audio. Speech recognition (Sarvam), the conversation engine and speech
 * synthesis all run on the server; every number on this page comes from the server's records.
 */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../../api/client";
import type {
  AudioTurnOut, CallView, DashboardRetailer, DashboardRetailers, Health, Message, ScenarioHints, SpeechOut,
  VoiceCapabilities,
} from "../../api/types";
import { Badge, cx, ErrorBox } from "../../components/ui";
import { humanize, languageName } from "../../lib/format";
import {
  browserRecognitionAvailable, extensionFor, listenOnce, MAX_RECORDING_MS, playClips, recognitionLocale,
  speakInBrowser, startRecording, synthesisLocale, type Recording,
} from "../../voice/speech";
import { Cart, CartTotal } from "./Cart";
import { STT_CHOICES } from "./helpers";
import { SessionState } from "./SessionState";
import { ToolCalls, ToolCallsHeader } from "./ToolCalls";
import { Transcript } from "./Transcript";

type Phase = null | "starting" | "recording" | "listening" | "transcribing" | "thinking" | "speaking" | "resetting"
  | "clock" | "ending";

const PHASE_TEXT: Record<Exclude<Phase, null>, string> = {
  starting: "Dialling (simulated)… the agent is preparing its opening line",
  recording: "● Recording… release the button (or click it again) to send",
  listening: "Listening with the browser's speech recognition…",
  transcribing: "Sarvam is transcribing, then the agent replies…",
  thinking: "The agent is thinking…",
  speaking: "The agent is speaking… (press the mic to interrupt)",
  resetting: "Ending the call and clearing this retailer's test activity…",
  clock: "Moving the simulated clock and recomputing the call queue…",
  ending: "Hanging up…",
};

const lastAgent = (v: CallView): Message | undefined => [...v.messages].reverse().find((m) => m.role === "agent");

export function AgentDashboardPage() {
  const qc = useQueryClient();
  const health = useQuery({ queryKey: ["health"], queryFn: () => api.get<Health>("/health"),
    refetchInterval: (q) => (q.state.status === "error" ? 5000 : false) });
  const caps = useQuery({ queryKey: ["voice", "caps"], queryFn: () => api.get<VoiceCapabilities>("/voice/capabilities"),
    refetchInterval: (q) => (q.state.status === "error" ? 5000 : false) });
  const list = useQuery({ queryKey: ["dashboard", "retailers"], queryFn: () => api.get<DashboardRetailers>("/dashboard/retailers"),
    refetchInterval: (q) => (q.state.status === "error" ? 5000 : false) });
  const hints = useQuery({ queryKey: ["dashboard", "scenarios"], staleTime: Infinity,
    queryFn: () => api.get<ScenarioHints>("/dashboard/scenarios") });

  const [rid, setRid] = useState(() => localStorage.getItem("agent.retailer") ?? "R024");
  const [callId, setCallId] = useState<string | null>(() => localStorage.getItem("agent.call"));
  const [search, setSearch] = useState("");
  const [voiceOut, setVoiceOut] = useState(true);
  const [sttLang, setSttLang] = useState("unknown");
  const [text, setText] = useState("");
  const [timeDraft, setTimeDraft] = useState<string | null>(null);
  const [phase, setPhaseState] = useState<Phase>(null);
  const [error, setError] = useState<unknown>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const phaseRef = useRef<Phase>(null);
  const recording = useRef<Recording | null>(null);
  const recordTimer = useRef<number | null>(null);
  const pressAt = useRef(0);
  const playback = useRef<AbortController | null>(null);
  const stopListening = useRef<(() => void) | null>(null);

  const setPhase = (p: Phase) => { phaseRef.current = p; setPhaseState(p); };

  useEffect(() => { localStorage.setItem("agent.retailer", rid); }, [rid]);
  useEffect(() => {
    if (callId) localStorage.setItem("agent.call", callId); else localStorage.removeItem("agent.call");
  }, [callId]);

  const call = useQuery({ queryKey: ["call", callId], enabled: !!callId, retry: false,
    queryFn: () => api.get<CallView>(`/calls/${callId}`) });
  // a remembered call that no longer exists (reset, fresh database) is forgotten
  useEffect(() => {
    if (call.error instanceof ApiError && call.error.status === 404) setCallId(null);
  }, [call.error]);
  const v = callId ? call.data ?? null : null;
  // a remembered call selects its retailer
  useEffect(() => { if (v && v.retailer_id !== rid) setRid(v.retailer_id); }, [v?.retailer_id]);

  const retailers = list.data?.retailers ?? [];
  const retailer = retailers.find((r) => r.retailer_id === rid) ?? null;
  const clock = list.data?.clock ?? health.data?.clock;
  const clockTime = clock ? clock.now.slice(11, 16) : "";
  const clockDate = clock?.snapshot_date ?? clock?.business_date ?? "";
  const providers = health.data?.providers;
  const voiceMode = caps.data?.provider.effective ?? "none";
  const live = !!v && !v.ended;
  const callLang = v?.language_current ?? retailer?.language ?? "en";
  const langCaps = caps.data?.languages.find((l) => l.code === callLang);
  const ttsOk = voiceMode === "sarvam" ? (langCaps?.sarvam_tts ?? true) : voiceMode === "browser";
  const micOk = live && v?.state !== "CALL_INITIATED" && (
    (voiceMode === "sarvam" && (langCaps?.sarvam_stt ?? true)) || (voiceMode === "browser" && browserRecognitionAvailable()));

  const engineLabel = !providers ? "…" : providers.llm.effective === "rule_based" ? "Rule-based (no AI key)"
    : `${providers.llm.effective === "gemini" ? "Gemini" : "Claude"} · ${providers.llm.model ?? ""}`;

  const shown = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return retailers;
    return retailers.filter((r) => [r.retailer_id, r.name, r.city, r.language_name, r.state]
      .some((x) => x?.toLowerCase().includes(q)));
  }, [retailers, search]);

  const presets = useMemo(() => {
    const find = (f: (r: DashboardRetailer) => boolean) => retailers.find(f);
    const out: { r: DashboardRetailer; label: string }[] = [];
    const add = (r: DashboardRetailer | undefined, label: string) => r && out.push({ r, label: `${r.retailer_id} · ${label}` });
    add(find((r) => r.retailer_id === "R024") ?? find((r) => r.language === "hi" && r.nba?.action === "CALL_NOW"), "Hindi order");
    add(find((r) => r.blocked_reasons.some((b) => b.code === "DNC")), "Do-Not-Call");
    add(find((r) => r.language === "ta" && r.nba?.action !== "SKIP_CALL"), "Tamil");
    add(find((r) => r.language === "as" && r.nba?.action !== "SKIP_CALL"), "Assamese (no TTS)");
    return out;
  }, [retailers]);

  // ------------------------------------------------------------------ helpers
  const setView = (view: CallView) => qc.setQueryData(["call", view.call_id], view);
  const refreshLists = () => Promise.all([
    qc.invalidateQueries({ queryKey: ["dashboard", "retailers"] }), qc.invalidateQueries({ queryKey: ["health"] })]);

  async function run(p: Exclude<Phase, null>, fn: () => Promise<void>) {
    setError(null); setNotice(null); setPhase(p);
    try { await fn(); } catch (e) { setError(e); } finally { if (phaseRef.current === p) setPhase(null); }
  }

  function stopPlayback() {
    playback.current?.abort();
    playback.current = null;
    if (typeof window !== "undefined" && "speechSynthesis" in window) window.speechSynthesis.cancel();
  }

  async function play(s: SpeechOut) {
    stopPlayback();
    const ctl = new AbortController();
    playback.current = ctl;
    setPhase("speaking");
    try { await playClips(s.clips, s.mime, ctl.signal); } finally {
      if (playback.current === ctl) playback.current = null;
      if (phaseRef.current === "speaking") setPhase(null);
    }
  }

  /** Speak one agent message: Sarvam on the server (timed and cached there), or the browser's voice. */
  async function speakMessage(id: string, m: Message) {
    if (!voiceOut || !m.text) return;
    if (voiceMode === "sarvam") {
      const lc = caps.data?.languages.find((l) => l.code === m.language);
      if (lc && !lc.sarvam_tts) {
        setNotice(`Sarvam has no ${languageName(m.language)} voice: the reply is shown as text.`);
        return;
      }
      const s = await api.post<SpeechOut>(`/calls/${id}/messages/${m.id}/speech`);
      void qc.invalidateQueries({ queryKey: ["call", id] }); // picks up the TTS time
      await play(s);
    } else if (voiceMode === "browser" && !speakInBrowser(m.text, synthesisLocale(m.language ?? "en"))) {
      setNotice(`This browser has no ${languageName(m.language)} voice: the reply is shown as text.`);
    }
  }

  // ------------------------------------------------------------------ actions
  function selectRetailer(id: string) {
    if (live) return;
    setRid(id);
    if (v && v.retailer_id !== id) setCallId(null);
    setError(null); setNotice(null);
  }

  const applyClock = (hhmm: string) => run("clock", async () => {
    if (!/^\d{2}:\d{2}$/.test(hhmm) || !clockDate) return;
    await api.put("/system/clock", { mode: "fixed", fixed_datetime: `${clockDate}T${hhmm}:00` });
    setTimeDraft(null);
    await refreshLists();
  });

  function pickPreset(r: DashboardRetailer) {
    selectRetailer(r.retailer_id);
    if (r.blocked_reasons.some((b) => b.code === "OUTSIDE_CALLING_WINDOW") && r.window_start) void applyClock(r.window_start);
  }

  const startCall = () => run("starting", async () => {
    stopPlayback();
    const view = await api.post<CallView>("/calls", { retailer_id: rid });
    setView(view);
    setCallId(view.call_id);
    void refreshLists();
    const opening = lastAgent(view);
    if (opening) await speakMessage(view.call_id, opening);
  });

  const hangUp = () => run("ending", async () => {
    if (!v) return;
    stopPlayback(); cancelRecording();
    setView(await api.post<CallView>(`/calls/${v.call_id}/end`, { reason: "operator hung up" }));
    void refreshLists();
  });

  const endAndReset = () => run("resetting", async () => {
    const id = v?.retailer_id ?? rid;
    stopPlayback(); cancelRecording();
    const out = await api.post<{ deleted: Record<string, number> }>(`/dashboard/retailers/${id}/reset`);
    setCallId(null); setText("");
    qc.removeQueries({ queryKey: ["call"] });
    await refreshLists();
    const n = Object.values(out.deleted).reduce((a, b) => a + b, 0);
    setNotice(n ? `${id} reset: its test calls, orders and exceptions were cleared. It can be called again.`
      : `${id} had no test activity to clear.`);
  });

  const sendText = (t: string) => run("thinking", async () => {
    if (!v || !t.trim()) return;
    stopPlayback();
    const view = await api.post<CallView>(`/calls/${v.call_id}/message`, { text: t.trim() });
    setView(view); setText("");
    if (view.ended) void refreshLists();
    const a = lastAgent(view);
    if (a) await speakMessage(view.call_id, a);
  });

  const replay = (m: Message) => run("speaking", async () => { if (v) await speakMessage(v.call_id, m); });

  // ------------------------------------------------------------------ microphone (hold to talk, or click to toggle)
  function cancelRecording() {
    if (recordTimer.current) window.clearTimeout(recordTimer.current);
    recordTimer.current = null;
    recording.current?.cancel();
    recording.current = null;
    stopListening.current?.();
  }

  async function micDown() {
    if (!v || !micOk) return;
    if (phaseRef.current === "recording") { await finishRecording(); return; }
    if (phaseRef.current === "listening") { stopListening.current?.(); return; }
    if (phaseRef.current && phaseRef.current !== "speaking") return;
    stopPlayback(); setError(null); setNotice(null);
    if (voiceMode === "sarvam") {
      try {
        pressAt.current = Date.now();
        setPhase("recording");
        recording.current = await startRecording();
        recordTimer.current = window.setTimeout(() => void finishRecording(), MAX_RECORDING_MS - 200);
      } catch (e) { setPhase(null); setError(e); }
      return;
    }
    // browser speech (no Sarvam key)
    try {
      const { result, stop } = listenOnce(recognitionLocale(v.language_current, v.llm_provider));
      stopListening.current = stop;
      setPhase("listening");
      const heard = await result;
      stopListening.current = null;
      setPhase(null);
      if (!heard.text) { setNotice("Didn't catch that. Try again or type the reply."); return; }
      await run("thinking", async () => {
        const view = await api.post<CallView>(`/calls/${v.call_id}/message`,
          { text: heard.text, stt_confidence: heard.confidence, input: "browser_voice" });
        setView(view);
        if (view.ended) void refreshLists();
        const a = lastAgent(view);
        if (a) await speakMessage(view.call_id, a);
      });
    } catch (e) { setPhase(null); setError(e); }
  }

  function micUp() {
    // held for a moment = push-to-talk: releasing sends. A quick click keeps recording until the next click.
    if (phaseRef.current === "recording" && Date.now() - pressAt.current > 400) void finishRecording();
  }

  async function finishRecording() {
    if (recordTimer.current) window.clearTimeout(recordTimer.current);
    recordTimer.current = null;
    const rec = recording.current;
    if (!rec || !v) return;
    recording.current = null;
    await run("transcribing", async () => {
      const blob = await rec.stop();
      const form = new FormData();
      form.append("file", blob, `turn.${extensionFor(blob.type)}`);
      form.append("speak_reply", String(voiceOut && ttsOk));
      form.append("language_code", sttLang);
      const out = await api.upload<AudioTurnOut>(`/calls/${v.call_id}/audio`, form);
      setView(out.call);
      if (out.call.ended) void refreshLists();
      if (!out.stt.heard) setNotice("No speech was recognised; the agent asked the retailer to repeat.");
      if (out.speech_error) setNotice(`Reply shown as text: ${out.speech_error.message}`);
      if (out.speech && voiceOut) await play(out.speech);
    });
  }

  // ------------------------------------------------------------------ render
  const working = phase && phase !== "recording" && phase !== "speaking" ? PHASE_TEXT[phase] : null;
  const notEligible = error instanceof ApiError && error.code === "NOT_ELIGIBLE"
    ? ((error.details.reasons ?? []) as { code: string }[]).map((r) => r.code) : [];

  return (
    <div className="flex min-h-screen flex-col bg-slate-100 lg:h-screen">
      <header className="space-y-2 border-b border-slate-200 bg-white px-4 py-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-baseline gap-x-3">
            <h1 className="text-base font-semibold text-slate-900">Marico GT Telecalling Agent</h1>
            <span className="text-xs text-slate-500">Live agent dashboard · simulated call (no phone number is dialled) · synthetic data</span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            <Pill tone={providers?.llm.effective === "rule_based" ? "warn" : "good"}
              title={providers?.llm.fallback_reason ?? "The engine that runs the conversation"}>
              {providers?.llm.effective === "rule_based" ? "RULE-BASED MODE" : `LLM ${providers?.llm.model ?? "…"}`}</Pill>
            <Pill tone={voiceMode === "sarvam" ? "good" : "warn"} title={caps.data?.provider.fallback_reason ?? undefined}>
              {voiceMode === "sarvam" ? `Voice ${caps.data?.provider.stt_model} / ${caps.data?.provider.tts_model} (${caps.data?.provider.tts_speaker})`
                : voiceMode === "browser" ? "Voice: browser speech (no Sarvam key)" : "Voice off"}</Pill>
            <Pill>as of {clockDate || "…"}</Pill>
            <Link to="/overview" className="rounded border border-slate-300 px-2 py-0.5 text-slate-600 hover:bg-slate-50">Console ↗</Link>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span className="text-xs font-medium text-slate-500">Retailer</span>
          <input value={search} onChange={(e) => setSearch(e.target.value)} disabled={live}
            placeholder="Search id, store, city" aria-label="Search retailers"
            className="w-40 rounded-md border border-slate-300 px-2 py-1 text-sm disabled:bg-slate-50" />
          <select value={rid} onChange={(e) => selectRetailer(e.target.value)} disabled={live} aria-label="Retailer"
            className="max-w-[20rem] rounded-md border border-slate-300 bg-white px-2 py-1 text-sm disabled:bg-slate-50">
            {!shown.some((r) => r.retailer_id === rid) && retailer && <option value={rid}>{optionLabel(retailer)}</option>}
            {shown.map((r) => <option key={r.retailer_id} value={r.retailer_id}>{optionLabel(r)}</option>)}
          </select>
          {presets.map((p) => (
            <button key={p.r.retailer_id} type="button" disabled={live || !!phase} onClick={() => pickPreset(p.r)}
              className={cx("rounded-md border px-2 py-1 text-xs disabled:opacity-50",
                p.r.retailer_id === rid ? "border-accent-600 bg-accent-50 text-accent-800" : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50")}>
              {p.label}</button>
          ))}
          <span className="ml-1 text-xs font-medium text-slate-500">Simulated time</span>
          <input type="time" value={timeDraft ?? clockTime} disabled={live || !!phase} aria-label="Simulated time"
            onChange={(e) => setTimeDraft(e.target.value)}
            onBlur={() => timeDraft && timeDraft !== clockTime && void applyClock(timeDraft)}
            onKeyDown={(e) => e.key === "Enter" && timeDraft && void applyClock(timeDraft)}
            className="rounded-md border border-slate-300 px-2 py-1 text-sm disabled:bg-slate-50" />
          <button type="button" disabled={live || !!phase || !retailer?.window_start}
            onClick={() => retailer?.window_start && void applyClock(retailer.window_start)}
            title="Move the simulated clock to the start of this retailer's calling window"
            className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs text-slate-700 hover:bg-slate-50 disabled:opacity-50">Window start</button>
          <div className="ml-auto flex items-center gap-2">
            <button type="button" onClick={() => void startCall()} disabled={live || !!phase || !retailer}
              className="rounded-md bg-accent-600 px-4 py-1.5 text-sm font-semibold text-white hover:bg-accent-700 disabled:bg-slate-300">Start Call</button>
            {live && <button type="button" onClick={() => void hangUp()} disabled={!!phase && phase !== "speaking"}
              className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50">Hang up</button>}
            <button type="button" onClick={() => void endAndReset()} disabled={!!phase && phase !== "speaking"}
              title="End any live call with this retailer and clear its test calls, orders and exceptions so it can be called again"
              className="rounded-md border border-red-300 bg-white px-3 py-1.5 text-sm font-medium text-red-700 hover:bg-red-50 disabled:opacity-50">End &amp; Reset</button>
            <button type="button" onClick={() => { setVoiceOut((x) => !x); stopPlayback(); }}
              className={cx("rounded-md border px-3 py-1.5 text-sm font-medium", voiceOut
                ? "border-green-400 bg-green-50 text-good-text" : "border-slate-300 bg-white text-slate-600")}>
              Voice Output: {voiceOut ? "On" : "Off"}</button>
          </div>
        </div>

        {retailer && <RetailerStrip r={retailer} onCall={live && v?.retailer_id === retailer.retailer_id} />}
      </header>

      {(health.isError || list.isError) && (
        <div className="mx-3 mt-2 rounded-md border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-800">
          <b>Cannot load data from the backend.</b>{" "}
          {health.error instanceof ApiError && (health.error.code === "NETWORK" || [500, 502, 503, 504].includes(health.error.status))
            ? "The backend (API server on port 8000) is not running or not reachable."
            : `The API answered with an error: ${String((list.error ?? health.error)?.message ?? "")}`}
          {" "}Start it in a terminal: <code className="rounded bg-white px-1">cd backend &amp;&amp; uv run uvicorn app.main:create_app --factory --reload --port 8000</code>
          {" "}then <button type="button" className="underline" onClick={() => { void health.refetch(); void list.refetch(); void caps.refetch(); }}>retry</button>.
        </div>
      )}
      {health.data?.startup_ingestion_error && (
        <div className="mx-3 mt-2 rounded-md border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-800">
          Workbook loading failed at startup: {health.data.startup_ingestion_error}
        </div>
      )}
      {(error !== null || notice) && (
        <div className="space-y-1 px-3 pt-2">
          {error !== null && <ErrorBox error={error} />}
          {notEligible.some((c) => c === "CONTACT_COOLDOWN" || c === "ATTEMPT_LIMIT") && (
            <p className="text-xs text-slate-700">This retailer was already called today. Press <b>End &amp; Reset</b> to clear its test calls and call again.</p>)}
          {notEligible.includes("OUTSIDE_CALLING_WINDOW") && (
            <p className="text-xs text-slate-700">Press <b>Window start</b> to move the simulated clock into the retailer's calling window.</p>)}
          {notice && <div className="rounded-md border border-amber-200 bg-amber-50 px-3 py-1.5 text-xs text-amber-900">{notice}</div>}
        </div>
      )}

      <main className="grid min-h-0 flex-1 gap-3 p-3 lg:grid-cols-[1.35fr_1fr_1fr] lg:grid-rows-2">
        <Panel title="1 · Live transcript" className="lg:row-span-2"
          right={<span className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-600">
            {!v ? "No call" : v.ended ? `Ended · ${humanize(v.outcome)}` : `Live · ${humanize(v.state)}`}</span>}
          footer={(
            <div className="space-y-2">
              {hints.data && (
                <details className="text-xs">
                  <summary className="cursor-pointer select-none text-slate-600">Scenario hints (Call_Scenarios): click one to put its retailer line in the box</summary>
                  <div className="mt-1 flex max-h-36 flex-wrap gap-1 overflow-y-auto">
                    <HintButton id="ID" label="confirm identity" line={hints.data.identity_line} onPick={setText} />
                    {hints.data.scenarios.map((s) => s.sample_line && (
                      <HintButton key={s.scenario_id} id={s.scenario_id} label={s.name} line={s.sample_line} onPick={setText}
                        title={`${s.setup}\nExpected: ${s.expected_behaviour}`} />
                    ))}
                  </div>
                </details>
              )}
              <div className="flex flex-wrap items-center gap-3">
                <button type="button" disabled={!micOk || (!!phase && phase !== "speaking" && phase !== "recording" && phase !== "listening")}
                  onPointerDown={(e) => { e.preventDefault(); e.currentTarget.setPointerCapture?.(e.pointerId); void micDown(); }}
                  onPointerUp={micUp}
                  onKeyDown={(e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); void micDown(); } }}
                  title={!micOk ? (live ? "Speech input is not available for this language or browser: type instead" : "Start a call first")
                    : voiceMode === "sarvam" ? "Hold to talk and release to send, or click once to start and again to send (max 25 s)"
                      : "Uses the browser's speech recognition"}
                  className={cx("select-none rounded-full px-6 py-3 text-sm font-semibold text-white shadow-sm transition disabled:bg-slate-300",
                    phase === "recording" || phase === "listening" ? "animate-pulse bg-red-600" : "bg-accent-600 hover:bg-accent-700")}>
                  {phase === "recording" ? "● Recording… release to send" : phase === "listening" ? "● Listening…"
                    : phase === "transcribing" ? "Transcribing…" : "🎤 Hold / Click to Speak"}
                </button>
                <label className="flex items-center gap-2 text-xs text-slate-600">STT language
                  <select value={sttLang} onChange={(e) => setSttLang(e.target.value)} disabled={voiceMode !== "sarvam"}
                    className="rounded-md border border-slate-300 bg-white px-2 py-1 text-sm">
                    {STT_CHOICES.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
                  </select>
                  <span className="text-slate-400">{sttLang === "unknown" ? "Sarvam detects it" : "manual choice"}</span>
                </label>
                <span className="text-xs text-slate-500">{phase ? PHASE_TEXT[phase] : v?.ended ? "The call has ended." : live ? "Your turn: speak or type as the retailer." : ""}</span>
              </div>
              <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); void sendText(text); }}>
                <input value={text} onChange={(e) => setText(e.target.value)} disabled={!live}
                  placeholder={live ? "Type the retailer's reply (any language)…" : "Start a call to reply"} aria-label="Retailer message"
                  className="min-w-0 flex-1 rounded-md border border-slate-300 px-3 py-2 text-sm disabled:bg-slate-50" />
                <button type="submit" disabled={!live || !text.trim() || (!!phase && phase !== "speaking")}
                  className="rounded-md bg-accent-600 px-4 py-2 text-sm font-semibold text-white hover:bg-accent-700 disabled:bg-slate-300">Send</button>
              </form>
            </div>
          )}>
          <Transcript call={v} onReplay={(m) => void replay(m)} replayable={voiceOut && voiceMode !== "none" && !phase}
            working={working} />
        </Panel>

        <Panel title="2 · Tool calls" className="lg:row-span-2" right={<ToolCallsHeader call={v} />}>
          <ToolCalls call={v} />
        </Panel>

        <Panel title="3 · Session state">
          <SessionState call={v} retailer={retailer} voiceOut={voiceOut} ttsOk={ttsOk} engineLabel={engineLabel} />
        </Panel>

        <Panel title="4 · Cart & order" right={<CartTotal call={v} />}>
          <Cart call={v} simulatedTime={clockTime || null} />
        </Panel>
      </main>
    </div>
  );
}

function optionLabel(r: DashboardRetailer): string {
  return `${r.retailer_id} · ${r.name} · ${r.city} · ${r.language_name} · ${r.window ?? "–"}${r.eligible ? "" : " ⛔"}`;
}

function RetailerStrip({ r, onCall }: { r: DashboardRetailer; onCall: boolean }) {
  const windowClosed = r.blocked_reasons.some((b) => b.code === "OUTSIDE_CALLING_WINDOW");
  return (
    <div className="flex flex-wrap items-center gap-1.5 text-xs">
      <span className="text-sm font-semibold text-slate-900">{r.retailer_id} · {r.name}</span>
      <span className="text-slate-500">{r.city}, {r.state} · {r.segment}</span>
      {onCall ? <Badge tone="accent">ON A CALL NOW</Badge> : r.eligible ? <Badge tone="good">ELIGIBLE</Badge>
        : <Badge tone="critical" title={r.blocked_reasons.map((b) => b.message).join("\n")}>NOT ELIGIBLE: {r.blocked_reasons.map((b) => humanize(b.code)).join(", ")}</Badge>}
      <Badge tone={windowClosed ? "warning" : "good"}>window {r.window ?? "–"}{windowClosed ? " (closed now)" : ""}</Badge>
      <Badge tone={r.tts_available ? "accent" : "warning"}>
        {r.language_name} → {r.tts_available ? `TTS ${r.language_name} (${r.sarvam_code})` : "no Sarvam voice: text only"}</Badge>
      {r.nba && <Badge tone="neutral" title={r.nba.explanation}>next action {humanize(r.nba.action)}
        {r.nba.priority_score !== null ? ` · priority ${r.nba.priority_score}` : ""}
        {r.nba.urgency !== null ? ` · urgency ${r.nba.urgency.toFixed(3)}` : ""}</Badge>}
    </div>
  );
}

function Panel({ title, right, children, footer, className }: { title: string; right?: ReactNode; children: ReactNode;
  footer?: ReactNode; className?: string }) {
  return (
    <section className={cx("flex min-h-[22rem] flex-col overflow-hidden rounded-lg border border-slate-200 bg-white lg:min-h-0", className)}>
      <header className="flex items-center justify-between border-b border-slate-100 px-3 py-2">
        <h2 className="text-sm font-semibold text-slate-900">{title}</h2>{right}
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto">{children}</div>
      {footer && <footer className="border-t border-slate-100 p-3">{footer}</footer>}
    </section>
  );
}

function Pill({ children, tone, title }: { children: ReactNode; tone?: "good" | "warn"; title?: string }) {
  return (
    <span title={title} className={cx("rounded-full px-2 py-0.5 font-medium", tone === "good" ? "bg-green-50 text-good-text ring-1 ring-green-200"
      : tone === "warn" ? "bg-amber-50 text-amber-800 ring-1 ring-amber-200" : "bg-slate-100 text-slate-600 ring-1 ring-slate-200")}>{children}</span>
  );
}

function HintButton({ id, label, line, onPick, title }: { id: string; label: string; line: string;
  onPick: (s: string) => void; title?: string }) {
  return (
    <button type="button" onClick={() => onPick(line)} title={title ? `${title}\n\nLine: ${line}` : line}
      className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-left text-[11px] text-slate-700 hover:bg-accent-50">
      <b>{id}</b> {label}
    </button>
  );
}
