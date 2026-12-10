/** Live agent dashboard: one screen to run and watch a simulated call end to end.
 *
 *  top bar        engine and voice status, retailer picker, quick picks, simulated time, the retailer to call
 *  voice stage    the animated orb (idle · listening · processing · speaking), Start Call, hold-to-talk, hang up,
 *                 End & Reset, voice output on/off
 *  transcript     the conversation as a chat, with per-turn STT / LLM / TTS timings, typing and scenario hints
 *  tool calls     every tool call the agent made, grouped by turn, with input, result and state changes
 *  session state  identity, privacy gate, order status, tools, language, voice, pre-call brief, audit
 *  cart           the cart and the order JSON
 *
 * The browser only records and plays audio. Speech recognition (Sarvam), the conversation engine and speech
 * synthesis all run on the server; every number on this page comes from the server's records. The orb only reads
 * audio levels: it never changes what is recorded or played.
 */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../../api/client";
import type {
  AudioTurnOut, CallView, DashboardRetailer, DashboardRetailers, Health, Message, ScenarioHints, SpeechOut,
  VoiceCapabilities,
} from "../../api/types";
import {
  IconAlert, IconCart, IconChevronDown, IconClock, IconExternal, IconInfo, IconKeyboard, IconLightbulb, IconLoader,
  IconMessage, IconMic, IconPhone, IconPhoneOff, IconReset, IconSearch, IconSend, IconShield, IconVolume,
  IconVolumeOff, IconWave, IconWrench, IconX,
} from "../../components/icons";
import { Badge, cx, ErrorBox } from "../../components/ui";
import { date, humanize, languageName } from "../../lib/format";
import { clipEnvelope, playbackMeter, sharedAudioContext, streamMeter, type Meter } from "../../voice/levels";
import {
  browserRecognitionAvailable, extensionFor, listenOnce, MAX_RECORDING_MS, playClips, recognitionLocale,
  speakInBrowser, startRecording, synthesisLocale, type Recording,
} from "../../voice/speech";
import { Cart, CartTotal } from "./Cart";
import { clockText, initials, isoMs, PHASE_TEXT, stageText, STT_CHOICES, type Phase } from "./helpers";
import { AuditLogButton, SessionState } from "./SessionState";
import { ToolCalls, ToolCallsHeader } from "./ToolCalls";
import { Transcript, type Pending } from "./Transcript";
import { orbModeFor, StateRail, VoiceOrb } from "./VoiceOrb";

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
  const [hintsOpen, setHintsOpen] = useState(false);
  const [speakingId, setSpeakingId] = useState<number | null>(null);
  const [browserSpeaking, setBrowserSpeaking] = useState(false);
  const phaseRef = useRef<Phase>(null);
  const recording = useRef<Recording | null>(null);
  const recordTimer = useRef<number | null>(null);
  const pressAt = useRef(0);
  const playback = useRef<AbortController | null>(null);
  const stopListening = useRef<(() => void) | null>(null);
  // the voice orb's live level (microphone while recording, the reply while it plays); display only
  const levelRef = useRef<(() => number | null) | null>(null);
  const meter = useRef<Meter | null>(null);

  const setPhase = (p: Phase) => { phaseRef.current = p; setPhaseState(p); };
  const attachMeter = (m: Meter | null) => {
    meter.current?.close();
    meter.current = m;
    levelRef.current = m ? m.level : null;
  };

  useEffect(() => { localStorage.setItem("agent.retailer", rid); }, [rid]);
  useEffect(() => {
    if (callId) localStorage.setItem("agent.call", callId); else localStorage.removeItem("agent.call");
  }, [callId]);
  useEffect(() => { if (phase !== "recording" && phase !== "speaking") attachMeter(null); }, [phase]);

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

  // browser voice (no Sarvam key) speaks on its own: watch it so the orb can show it
  useEffect(() => {
    if (voiceMode !== "browser" || typeof window === "undefined" || !("speechSynthesis" in window)) return;
    const id = window.setInterval(() => setBrowserSpeaking(window.speechSynthesis.speaking), 250);
    return () => { window.clearInterval(id); setBrowserSpeaking(false); };
  }, [voiceMode]);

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
    setSpeakingId(s.message_id);
    const measured = s.clips.map((c) => clipEnvelope(c, s.mime)); // decoded aside, only for the orb
    try {
      await playClips(s.clips, s.mime, ctl.signal, (audio, i) => attachMeter(playbackMeter(audio, measured[i])));
    } finally {
      if (playback.current === ctl) playback.current = null;
      if (phaseRef.current === "speaking") setPhase(null);
      setSpeakingId((id) => (id === s.message_id ? null : id));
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
        sharedAudioContext(); // created during the click, so the orb's level meter is allowed to run
        recording.current = await startRecording();
        attachMeter(streamMeter(recording.current.stream));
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
  const orbMode = orbModeFor(phase, browserSpeaking);
  const { headline, detail } = stageText(phase, v, retailer, micOk, browserSpeaking);
  const working: Pending | null = !phase || phase === "speaking" ? null
    : phase === "starting" || phase === "thinking" ? { side: "agent", text: PHASE_TEXT[phase] }
      : phase === "recording" || phase === "listening" || phase === "transcribing" ? { side: "retailer", text: PHASE_TEXT[phase] }
        : { side: "system", text: PHASE_TEXT[phase] };
  const notEligible = error instanceof ApiError && error.code === "NOT_ELIGIBLE"
    ? ((error.details.reasons ?? []) as { code: string }[]).map((r) => r.code) : [];
  const hot = phase === "recording" || phase === "listening";
  const micBusy = !!phase && phase !== "speaking" && phase !== "recording" && phase !== "listening";
  const callBusy = !!phase && phase !== "speaking";

  return (
    <div className="app-backdrop flex min-h-screen flex-col xl:h-screen">
      <header className="border-b border-slate-200/70 bg-white/75 backdrop-blur-xl">
        {/* brand and status */}
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-2.5 sm:px-5">
          <div className="flex min-w-0 items-center gap-3">
            <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-xl bg-gradient-to-br from-accent-500 via-violet-500 to-cyan-400 text-white shadow-md shadow-accent-500/30">
              <IconWave size={18} /></span>
            <div className="min-w-0">
              <h1 className="truncate text-[15px] font-semibold tracking-tight text-slate-900">Marico GT Telecalling Agent</h1>
              <p className="truncate text-xs text-slate-500">Live agent dashboard · simulated call (no phone number is dialled) · synthetic data</p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <StatusPill tone={!providers ? "neutral" : providers.llm.effective === "rule_based" ? "warn" : "good"}
              title={providers?.llm.fallback_reason ?? "The engine that runs the conversation"}>
              {!providers ? "Engine …" : providers.llm.effective === "rule_based" ? "RULE-BASED MODE" : (
                <>AI MODE ({providers.llm.effective === "gemini" ? "Gemini" : "Claude"})
                  <span className="hidden font-normal opacity-70 lg:inline">· {providers.llm.model ?? ""}</span></>
              )}
            </StatusPill>
            <StatusPill tone={voiceMode === "sarvam" ? "good" : caps.data ? "warn" : "neutral"}
              title={caps.data?.provider.fallback_reason ?? "Speech-to-text and text-to-speech"}>
              {voiceMode === "sarvam" ? (
                <>Voice · Sarvam<span className="hidden font-normal opacity-70 lg:inline">
                  · {caps.data?.provider.stt_model} / {caps.data?.provider.tts_model} ({caps.data?.provider.tts_speaker})</span></>
              ) : voiceMode === "browser" ? "Voice: browser speech (no Sarvam key)" : caps.data ? "Voice off" : "Voice …"}
            </StatusPill>
            <StatusPill title="The business date the simulated clock runs on">as of {clockDate ? date(clockDate) : "…"}</StatusPill>
            <Link to="/overview"
              className="inline-flex items-center gap-1 rounded-full bg-slate-900 px-3 py-1 text-[11px] font-medium text-white shadow-sm transition hover:bg-slate-700">
              Console <IconExternal size={11} /></Link>
          </div>
        </div>

        {/* who to call, and when */}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-slate-100 px-4 py-2 sm:px-5">
          <div className="flex min-w-0 items-center rounded-xl bg-white shadow-sm ring-1 ring-slate-200 transition focus-within:ring-2 focus-within:ring-accent-500/40">
            <IconSearch size={14} className="ml-3 shrink-0 text-slate-400" />
            <input value={search} onChange={(e) => setSearch(e.target.value)} disabled={live}
              placeholder="Search id, store, city" aria-label="Search retailers"
              className="w-28 min-w-0 bg-transparent px-2 py-2 text-sm text-slate-800 outline-none placeholder:text-slate-400 disabled:cursor-not-allowed disabled:text-slate-400 sm:w-[9.5rem] min-[1800px]:w-40" />
            <span aria-hidden className="h-5 w-px shrink-0 bg-slate-200" />
            <div className="relative min-w-0">
              <select value={rid} onChange={(e) => selectRetailer(e.target.value)} disabled={live} aria-label="Retailer"
                className="w-full max-w-[16rem] min-w-0 appearance-none truncate bg-transparent py-2 pl-3 pr-8 text-sm font-medium text-slate-800 outline-none disabled:cursor-not-allowed disabled:text-slate-400 min-[1800px]:max-w-[22rem]">
                {!shown.some((r) => r.retailer_id === rid) && retailer && <option value={rid}>{optionLabel(retailer)}</option>}
                {shown.map((r) => <option key={r.retailer_id} value={r.retailer_id}>{optionLabel(r)}</option>)}
              </select>
              <IconChevronDown size={14} className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400" />
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-0.5 hidden text-[11px] font-medium uppercase tracking-wider text-slate-400 min-[1800px]:inline">Quick picks</span>
            {presets.map((p) => (
              <button key={p.r.retailer_id} type="button" disabled={live || !!phase} onClick={() => pickPreset(p.r)}
                className={cx("rounded-full px-3 py-1.5 text-xs font-medium ring-1 ring-inset transition disabled:cursor-not-allowed disabled:opacity-50",
                  p.r.retailer_id === rid ? "bg-accent-600 text-white shadow-sm shadow-accent-600/25 ring-accent-600"
                    : "bg-white text-slate-600 ring-slate-200 hover:text-slate-900 hover:ring-slate-300")}>
                {p.label}</button>
            ))}
          </div>
          <div className="flex items-center gap-1.5 xl:ml-auto">
            <label className="flex items-center gap-2 rounded-xl bg-white py-1.5 pl-3 pr-2 shadow-sm ring-1 ring-slate-200 transition focus-within:ring-2 focus-within:ring-accent-500/40">
              <IconClock size={14} className="shrink-0 text-slate-400" />
              <span className="text-[11px] font-medium uppercase tracking-wider text-slate-400">Simulated time</span>
              <input type="time" value={timeDraft ?? clockTime} disabled={live || !!phase} aria-label="Simulated time"
                onChange={(e) => setTimeDraft(e.target.value)}
                onBlur={() => timeDraft && timeDraft !== clockTime && void applyClock(timeDraft)}
                onKeyDown={(e) => e.key === "Enter" && timeDraft && void applyClock(timeDraft)}
                className="bg-transparent text-sm font-medium tabular-nums text-slate-800 outline-none disabled:cursor-not-allowed disabled:text-slate-400" />
            </label>
            <button type="button" disabled={live || !!phase || !retailer?.window_start}
              onClick={() => retailer?.window_start && void applyClock(retailer.window_start)}
              title="Move the simulated clock to the start of this retailer's calling window"
              className="rounded-xl bg-white px-3 py-2 text-xs font-medium text-slate-700 shadow-sm ring-1 ring-inset ring-slate-200 transition hover:bg-slate-50 hover:text-slate-900 disabled:cursor-not-allowed disabled:opacity-50">
              Window start</button>
          </div>
        </div>

        {retailer && <RetailerStrip r={retailer} onCall={live && v?.retailer_id === retailer.retailer_id} />}
      </header>

      {(health.isError || list.isError) && (
        <div role="alert" className="mx-4 mt-3 flex items-start gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800 sm:mx-5">
          <IconAlert size={16} className="mt-0.5 shrink-0 text-red-500" />
          <div>
            <b>Cannot load data from the backend.</b>{" "}
            {health.error instanceof ApiError && (health.error.code === "NETWORK" || [500, 502, 503, 504].includes(health.error.status))
              ? "The backend (API server on port 8000) is not running or not reachable."
              : `The API answered with an error: ${String((list.error ?? health.error)?.message ?? "")}`}
            {" "}Start the app from the project folder: <code className="rounded-md bg-white px-1.5 py-0.5 font-mono text-xs ring-1 ring-red-200">./start.sh</code>
            {" "}then <button type="button" className="font-medium underline" onClick={() => { void health.refetch(); void list.refetch(); void caps.refetch(); }}>retry</button>.
          </div>
        </div>
      )}
      {health.data?.startup_ingestion_error && (
        <div role="alert" className="mx-4 mt-3 flex items-start gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800 sm:mx-5">
          <IconAlert size={16} className="mt-0.5 shrink-0 text-red-500" />
          <div>Workbook loading failed at startup: {health.data.startup_ingestion_error}</div>
        </div>
      )}

      <main className="grid flex-1 grid-cols-1 gap-4 p-4 sm:px-5 xl:gap-3.5 xl:py-3.5 lg:grid-cols-[20rem_minmax(0,1fr)] xl:min-h-0 xl:grid-cols-[21rem_minmax(0,1.25fr)_minmax(0,1fr)] xl:grid-rows-[minmax(0,1fr)]">
        <div className="contents lg:flex lg:h-[48rem] lg:flex-col lg:gap-4 xl:h-auto xl:min-h-0">
          {/* the voice stage */}
          <section aria-label="Voice agent"
            className="stage-backdrop relative order-1 flex shrink-0 flex-col overflow-hidden rounded-2xl text-white shadow-xl shadow-indigo-950/20 ring-1 ring-white/10 lg:order-none">
            <div className="flex items-center justify-between gap-2 px-4 pt-3">
              <CallBadge call={v} live={live} />
              <button type="button" onClick={() => { setVoiceOut((x) => !x); stopPlayback(); }} aria-pressed={voiceOut}
                title="Play the agent's replies aloud"
                className={cx("inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-medium ring-1 ring-inset transition",
                  voiceOut ? "bg-white/10 text-white ring-white/15 hover:bg-white/15" : "text-white/50 ring-white/10 hover:bg-white/5 hover:text-white/80")}>
                {voiceOut ? <IconVolume size={13} /> : <IconVolumeOff size={13} />}Voice Output: {voiceOut ? "On" : "Off"}
              </button>
            </div>
            <div className="mx-auto aspect-square w-[clamp(7.5rem,17vh,12.5rem)]">
              <VoiceOrb mode={orbMode} level={levelRef} />
            </div>
            <div className="-mt-1 px-5 text-center">
              <div className="text-lg font-semibold tracking-tight" aria-live="polite">{headline}</div>
              <p className="mx-auto mt-1 min-h-[2.6em] max-w-[18rem] text-xs leading-snug text-white/60">{detail}</p>
            </div>
            <div className="px-4 pt-2"><StateRail mode={orbMode} /></div>
            <div className="space-y-2 p-3.5">
              {live ? (
                <button type="button" disabled={!micOk || micBusy}
                  onPointerDown={(e) => { e.preventDefault(); e.currentTarget.setPointerCapture?.(e.pointerId); void micDown(); }}
                  onPointerUp={micUp}
                  onKeyDown={(e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); void micDown(); } }}
                  onContextMenu={(e) => e.preventDefault()}
                  title={!micOk ? "Speech input is not available for this language or browser: type instead"
                    : voiceMode === "sarvam" ? "Hold to talk and release to send, or click once to start and again to send (max 25 s)"
                      : "Uses the browser's speech recognition"}
                  className={cx("flex h-11 w-full touch-none select-none items-center justify-center gap-2 rounded-xl text-sm font-semibold transition",
                    hot ? "animate-mic-ring bg-rose-500 text-white"
                      : "bg-white text-slate-900 shadow-lg shadow-black/25 hover:bg-accent-50 active:scale-[0.985]",
                    "disabled:cursor-not-allowed disabled:bg-white/10 disabled:text-white/40 disabled:shadow-none")}>
                  {phase === "transcribing" ? <IconLoader size={17} className="animate-spin" /> : <IconMic size={17} />}
                  {phase === "recording" ? "Recording… release to send" : phase === "listening" ? "Listening… click to stop"
                    : phase === "transcribing" ? "Transcribing…" : "Hold to talk"}
                </button>
              ) : (
                <button type="button" onClick={() => void startCall()} disabled={live || !!phase || !retailer}
                  className="flex h-11 w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-accent-500 via-violet-500 to-fuchsia-500 text-sm font-semibold text-white shadow-lg shadow-violet-950/40 transition hover:brightness-110 active:scale-[0.985] disabled:cursor-not-allowed disabled:from-white/10 disabled:via-white/10 disabled:to-white/10 disabled:text-white/40 disabled:shadow-none">
                  {phase === "starting" ? <IconLoader size={17} className="animate-spin" /> : <IconPhone size={16} />}Start Call
                </button>
              )}
              <div className={cx("grid gap-2", live ? "grid-cols-2" : "grid-cols-1")}>
                {live && (
                  <button type="button" onClick={() => void hangUp()} disabled={callBusy}
                    className="flex h-9 items-center justify-center gap-1.5 rounded-xl bg-rose-500/15 text-[13px] font-medium text-rose-100 ring-1 ring-inset ring-rose-400/30 transition hover:bg-rose-500/25 disabled:cursor-not-allowed disabled:opacity-40">
                    <IconPhoneOff size={15} />Hang up</button>
                )}
                <button type="button" onClick={() => void endAndReset()} disabled={callBusy}
                  title="End any live call with this retailer and clear its test calls, orders and exceptions so it can be called again"
                  className="flex h-9 items-center justify-center gap-1.5 rounded-xl bg-white/[0.06] text-[13px] font-medium text-white/80 ring-1 ring-inset ring-white/10 transition hover:bg-white/10 hover:text-white disabled:cursor-not-allowed disabled:opacity-40">
                  <IconReset size={14} />End &amp; Reset</button>
              </div>
            </div>
          </section>

          <Panel icon={<IconShield size={15} />} title="Session state" className="order-4 lg:order-none lg:min-h-0 lg:flex-1"
            right={v ? <AuditLogButton callId={v.call_id} /> : undefined}>
            <SessionState call={v} retailer={retailer} voiceOut={voiceOut} ttsOk={ttsOk} engineLabel={engineLabel} />
          </Panel>
        </div>

        <Panel icon={<IconMessage size={15} />} title="Live transcript" className="order-2 h-[40rem] lg:order-none lg:h-[48rem] xl:h-auto xl:min-h-0"
          right={(
            <span className={cx("inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-medium ring-1 ring-inset",
              live ? "bg-emerald-50 text-emerald-700 ring-emerald-200" : "bg-slate-50 text-slate-600 ring-slate-200")}>
              {live && <span aria-hidden className="size-1.5 animate-pulse rounded-full bg-emerald-500" />}
              {!v ? "No call" : v.ended ? `Ended · ${humanize(v.outcome)}` : `Live · ${humanize(v.state)}`}</span>
          )}
          footer={(
            <div className="space-y-2">
              {hintsOpen && hints.data && (
                <div className="scroll-thin max-h-40 animate-fade-up overflow-y-auto rounded-xl bg-white p-2.5 ring-1 ring-inset ring-slate-200">
                  <p className="px-0.5 pb-2 text-[11px] text-slate-500">Lines from the workbook's Call_Scenarios: click one to put its retailer line in the box.</p>
                  <div className="flex flex-wrap gap-1.5">
                    <HintButton id="ID" label="confirm identity" line={hints.data.identity_line} onPick={setText} />
                    {hints.data.scenarios.map((s) => s.sample_line && (
                      <HintButton key={s.scenario_id} id={s.scenario_id} label={s.name} line={s.sample_line} onPick={setText}
                        title={`${s.setup}\nExpected: ${s.expected_behaviour}`} />
                    ))}
                  </div>
                </div>
              )}
              <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); void sendText(text); }}>
                <div className="flex min-w-0 flex-1 items-center gap-2 rounded-xl bg-white pl-3 shadow-sm ring-1 ring-inset ring-slate-200 transition focus-within:ring-2 focus-within:ring-accent-500/50">
                  <IconKeyboard size={15} className="shrink-0 text-slate-400" />
                  <input value={text} onChange={(e) => setText(e.target.value)} disabled={!live}
                    placeholder={live ? "Type the retailer's reply (any language)…" : "Start a call to reply"} aria-label="Retailer message"
                    className="min-w-0 flex-1 bg-transparent py-2.5 pr-3 text-sm text-slate-800 outline-none placeholder:text-slate-400 disabled:cursor-not-allowed" />
                </div>
                <button type="submit" aria-label="Send" title="Send" disabled={!live || !text.trim() || (!!phase && phase !== "speaking")}
                  className="grid size-10 shrink-0 place-items-center rounded-xl bg-accent-600 text-white shadow-md shadow-accent-600/25 transition hover:bg-accent-700 active:scale-95 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-400 disabled:shadow-none">
                  <IconSend size={16} /></button>
              </form>
              <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5">
                <button type="button" onClick={() => setHintsOpen((o) => !o)} aria-expanded={hintsOpen} disabled={!hints.data}
                  className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs font-medium text-slate-500 transition hover:bg-white hover:text-slate-800 disabled:opacity-50">
                  <IconLightbulb size={14} />Scenario hints
                  <IconChevronDown size={13} className={cx("transition-transform", hintsOpen && "rotate-180")} /></button>
                <label className="flex items-center gap-2 text-xs text-slate-500">STT language
                  <span className="relative">
                    <select value={sttLang} onChange={(e) => setSttLang(e.target.value)} disabled={voiceMode !== "sarvam"}
                      className="appearance-none rounded-lg bg-white py-1 pl-2.5 pr-7 text-xs font-medium text-slate-700 shadow-sm outline-none ring-1 ring-inset ring-slate-200 disabled:text-slate-400">
                      {STT_CHOICES.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
                    </select>
                    <IconChevronDown size={12} className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 text-slate-400" />
                  </span>
                  <span className="hidden text-slate-400 sm:inline">{sttLang === "unknown" ? "Sarvam detects it" : "manual choice"}</span>
                </label>
              </div>
            </div>
          )}>
          {(error !== null || notice) && (
            <div className="sticky top-0 z-10 space-y-2 bg-gradient-to-b from-white from-70% to-white/0 px-4 pb-3 pt-3">
              {error !== null && <ErrorBox error={error} onDismiss={() => setError(null)} />}
              {notEligible.some((c) => c === "CONTACT_COOLDOWN" || c === "ATTEMPT_LIMIT") && (
                <Hint>This retailer was already called today. Press <b>End &amp; Reset</b> to clear its test calls and call again.</Hint>)}
              {notEligible.includes("OUTSIDE_CALLING_WINDOW") && (
                <Hint>Press <b>Window start</b> to move the simulated clock into the retailer's calling window.</Hint>)}
              {notice && (
                <div className="flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50/95 px-3 py-2 text-xs leading-relaxed text-amber-900">
                  <IconInfo size={15} className="mt-px shrink-0 text-amber-500" />
                  <span className="min-w-0 flex-1">{notice}</span>
                  <button type="button" aria-label="Dismiss" onClick={() => setNotice(null)}
                    className="-my-0.5 rounded-md p-0.5 text-amber-500 transition hover:bg-amber-100 hover:text-amber-800"><IconX size={14} /></button>
                </div>
              )}
            </div>
          )}
          <Transcript call={v} onReplay={(m) => void replay(m)} replayable={voiceOut && voiceMode !== "none" && !phase}
            working={working} speakingId={speakingId} />
        </Panel>

        <div className="contents lg:col-span-2 lg:grid lg:grid-cols-2 lg:gap-4 xl:col-span-1 xl:flex xl:min-h-0 xl:flex-col">
          <Panel icon={<IconWrench size={15} />} title="Tool calls" right={<ToolCallsHeader call={v} />}
            className="order-3 h-[30rem] lg:order-none lg:h-[32rem] xl:h-auto xl:min-h-0 xl:flex-[3]">
            <ToolCalls call={v} />
          </Panel>
          <Panel icon={<IconCart size={15} />} title="Cart & order" right={<CartTotal call={v} />}
            className="order-5 h-[30rem] lg:order-none lg:h-[32rem] xl:h-auto xl:min-h-0 xl:flex-[2]">
            <Cart call={v} simulatedTime={clockTime || null} />
          </Panel>
        </div>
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
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-slate-100 px-4 py-2 sm:px-5">
      <div className="flex min-w-0 items-center gap-2.5">
        <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-full bg-gradient-to-br from-slate-700 to-slate-900 text-[11px] font-semibold text-white shadow-sm">
          {initials(r.name)}</span>
        <div className="min-w-0 leading-tight">
          <div className="truncate text-sm font-semibold text-slate-900">{r.retailer_id} · {r.name}</div>
          <div className="truncate text-xs text-slate-500">{r.city}, {r.state} · {r.segment}</div>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        {onCall ? <Badge tone="accent">ON A CALL NOW</Badge> : r.eligible ? <Badge tone="good">ELIGIBLE</Badge>
          : <Badge tone="critical" title={r.blocked_reasons.map((b) => b.message).join("\n")}>NOT ELIGIBLE: {r.blocked_reasons.map((b) => humanize(b.code)).join(", ")}</Badge>}
        <Badge tone={windowClosed ? "warning" : "good"}>window {r.window ?? "–"}{windowClosed ? " (closed now)" : ""}</Badge>
        <Badge tone={r.tts_available ? "accent" : "warning"}>
          {r.language_name} → {r.tts_available ? `TTS ${r.language_name} (${r.sarvam_code})` : "no Sarvam voice: text only"}</Badge>
        {r.nba && <Badge tone="neutral" title={r.nba.explanation}>next action {humanize(r.nba.action)}
          {r.nba.priority_score !== null ? ` · priority ${r.nba.priority_score}` : ""}
          {r.nba.urgency !== null ? ` · urgency ${r.nba.urgency.toFixed(3)}` : ""}</Badge>}
      </div>
    </div>
  );
}

/** Live and how long, or how long the call lasted. Real (wall-clock) time, not the simulated clock. */
function CallBadge({ call, live }: { call: CallView | null; live: boolean }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!live) return;
    setNow(Date.now());
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [live]);
  if (!call) {
    return (
      <span className="inline-flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-white/45">
        <span aria-hidden className="size-1.5 rounded-full bg-white/30" />No active call</span>
    );
  }
  const start = isoMs(call.started_at);
  const end = isoMs(call.ended_at);
  const took = start === null ? null : clockText((live ? Math.max(now, start) : end ?? now) - start);
  if (!live) {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full bg-white/[0.06] px-2.5 py-1 text-[11px] font-medium text-white/60 ring-1 ring-inset ring-white/10">
        <span aria-hidden className="size-1.5 rounded-full bg-white/40" />Ended{took && <span className="font-mono">· {took}</span>}</span>
    );
  }
  return (
    <span className="inline-flex items-center gap-2 rounded-full bg-rose-500/15 px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wider text-rose-100 ring-1 ring-inset ring-rose-400/30"
      title="Real time since the call started">
      <span aria-hidden className="relative flex size-2">
        <span className="absolute inline-flex size-full animate-ping rounded-full bg-rose-400 opacity-75" />
        <span className="relative inline-flex size-2 rounded-full bg-rose-400" />
      </span>
      Live{took && <span className="font-mono font-medium normal-case tracking-normal text-rose-100/80">{took}</span>}
    </span>
  );
}

function Panel({ icon, title, right, children, footer, className }: { icon: ReactNode; title: string; right?: ReactNode;
  children: ReactNode; footer?: ReactNode; className?: string }) {
  return (
    <section className={cx("flex min-h-0 flex-col overflow-hidden rounded-2xl bg-white ring-1 ring-slate-900/[0.06]",
      "shadow-[0_1px_2px_rgb(15_23_42/0.04),0_12px_32px_-18px_rgb(15_23_42/0.22)]", className)}>
      <header className="flex items-center justify-between gap-3 px-4 py-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <span aria-hidden className="grid size-7 shrink-0 place-items-center rounded-lg bg-accent-50 text-accent-600 ring-1 ring-inset ring-accent-100">{icon}</span>
          <h2 className="truncate text-sm font-semibold tracking-tight text-slate-900">{title}</h2>
        </div>
        {right}
      </header>
      <div className="scroll-thin relative flex min-h-0 flex-1 flex-col overflow-y-auto border-t border-slate-100">{children}</div>
      {footer && <footer className="border-t border-slate-100 bg-slate-50/70 p-3">{footer}</footer>}
    </section>
  );
}

function StatusPill({ children, tone = "neutral", title }: { children: ReactNode; tone?: "good" | "warn" | "neutral"; title?: string }) {
  return (
    <span title={title} className={cx("inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-1 text-[11px] font-medium ring-1 ring-inset",
      tone === "good" ? "bg-emerald-50/80 text-emerald-800 ring-emerald-200"
        : tone === "warn" ? "bg-amber-50 text-amber-800 ring-amber-200" : "bg-white/80 text-slate-600 ring-slate-200")}>
      {tone !== "neutral" && <span aria-hidden className={cx("size-1.5 rounded-full", tone === "good" ? "bg-emerald-500" : "bg-amber-500")} />}
      {children}
    </span>
  );
}

function Hint({ children }: { children: ReactNode }) {
  return (
    <p className="flex items-start gap-2 rounded-xl bg-white px-3 py-2 text-xs leading-relaxed text-slate-700 ring-1 ring-inset ring-slate-200">
      <IconLightbulb size={14} className="mt-px shrink-0 text-accent-500" /><span>{children}</span>
    </p>
  );
}

function HintButton({ id, label, line, onPick, title }: { id: string; label: string; line: string;
  onPick: (s: string) => void; title?: string }) {
  return (
    <button type="button" onClick={() => onPick(line)} title={title ? `${title}\n\nLine: ${line}` : line}
      className="rounded-lg bg-slate-50 px-2 py-1 text-left text-[11px] text-slate-600 ring-1 ring-inset ring-slate-200 transition hover:bg-accent-50 hover:text-accent-800 hover:ring-accent-200">
      <b className="font-semibold text-slate-800">{id}</b> {label}
    </button>
  );
}
