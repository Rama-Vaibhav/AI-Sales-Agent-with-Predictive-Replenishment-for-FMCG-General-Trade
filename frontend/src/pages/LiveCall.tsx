import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/client";
import type { AudioTurnOut, CallListItem, CallView, Message, SpeechOut, VoiceCapabilities } from "../api/types";
import { ModeBadge } from "../components/Layout";
import {
  Badge, Button, Card, cx, Empty, ErrorBox, KeyValue, PageHeader, QueryView, StatusBadge, Table, Td,
} from "../components/ui";
import { dateTime, humanize, inr, languageName } from "../lib/format";
import {
  browserRecognitionAvailable, browserVoiceFor, extensionFor, listenOnce, playClips, recognitionLocale, speakInBrowser,
  startRecording, synthesisLocale, type Recording,
} from "../voice/speech";
import { useVoicesVersion } from "../voice/useVoices";

export function CallListPage() {
  const calls = useQuery({ queryKey: ["calls"], queryFn: () => api.get<CallListItem[]>("/calls", { limit: 200 }) });
  return (
    <div>
      <PageHeader title="Live call"
        subtitle={<>Calls are simulated in the browser: no phone call is placed. Start one from <Link className="text-accent-700 underline" to="/queue">today's call queue</Link> or a retailer's page, then talk or type as the retailer.</>} />
      <Card title="Recent calls">
        <QueryView q={calls} isEmpty={(c) => c.length === 0} empty="No calls yet.">
          {(c) => (
            <Table head={["Started (business time)", "Retailer", "State", "Outcome", "Engine", "Turns", "Orders", ""]}>
              {c.map((x) => (
                <tr key={x.call_id} className="hover:bg-slate-50">
                  <Td>{dateTime(x.business_started_at ?? x.started_at)}</Td>
                  <Td><Link className="text-accent-700 hover:underline" to={`/retailers/${x.retailer_id}`}>{x.retailer_id}</Link></Td>
                  <Td>{humanize(x.state)}</Td>
                  <Td><StatusBadge status={x.outcome ?? (x.ended_at ? null : "IN_PROGRESS")} /></Td>
                  <Td><ModeBadge engine={x.llm_provider} /></Td>
                  <Td>{x.turns}</Td>
                  <Td>{x.orders}</Td>
                  <Td><Link className="font-medium text-accent-700 hover:underline" to={`/calls/${x.call_id}`}>Open</Link></Td>
                </tr>
              ))}
            </Table>
          )}
        </QueryView>
      </Card>
    </div>
  );
}

type MicState = "idle" | "listening" | "recording" | "sending";

export function LiveCallPage() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const call = useQuery({ queryKey: ["call", id], queryFn: () => api.get<CallView>(`/calls/${id}`) });
  const caps = useQuery({ queryKey: ["voice", "caps"], queryFn: () => api.get<VoiceCapabilities>("/voice/capabilities") });
  const [text, setText] = useState("");
  const [showTools, setShowTools] = useState(false);
  const [autoSpeak, setAutoSpeak] = useState(true);
  const [mic, setMic] = useState<MicState>("idle");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const recording = useRef<Recording | null>(null);
  const stopListening = useRef<(() => void) | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  useVoicesVersion();

  const v = call.data;
  const voiceMode = caps.data?.provider.effective ?? "none";
  const lang = v?.language_current ?? "en";
  const langCaps = caps.data?.languages.find((l) => l.code === lang);

  const setView = (view: CallView) => {
    qc.setQueryData(["call", id], view);
    qc.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "call" });
  };

  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }); }, [v?.messages.length]);

  async function speakAgent(view: CallView, speech?: SpeechOut | null) {
    if (!autoSpeak) return;
    const last = [...view.messages].reverse().find((m) => m.role === "agent");
    if (!last?.text) return;
    try {
      if (voiceMode === "sarvam") {
        if (langCaps && !langCaps.sarvam_tts && last.language === lang) {
          setNotice(`Spoken replies are not available in ${languageName(lang)}; the reply is shown as text.`);
          return;
        }
        const s = speech ?? await api.post<SpeechOut>(`/calls/${id}/messages/${last.id}/speech`);
        await playClips(s.clips, s.mime);
      } else if (voiceMode === "browser") {
        if (!speakInBrowser(last.text, synthesisLocale(last.language ?? lang))) {
          setNotice(`This browser has no ${languageName(last.language ?? lang)} voice; the reply is shown as text.`);
        }
      }
    } catch (e) {
      setNotice(`Could not play the reply: ${e instanceof Error ? e.message : String(e)}`);
    }
  }

  const send = useMutation({
    mutationFn: (body: { text: string; stt_confidence?: number | null }) =>
      api.post<CallView>(`/calls/${id}/message`, body.stt_confidence == null ? { text: body.text } : body),
    onSuccess: (view) => { setView(view); setText(""); void speakAgent(view); },
    onError: setError,
  });
  const end = useMutation({ mutationFn: () => api.post<CallView>(`/calls/${id}/end`, { reason: "ended by operator" }),
    onSuccess: setView, onError: setError });
  const simulate = useMutation({ mutationFn: (outcome: string) => api.post<CallView>(`/calls/${id}/simulate-outcome`, { outcome }),
    onSuccess: setView, onError: setError });

  function submitText() {
    const t = text.trim();
    if (!t || send.isPending) return;
    setError(null); setNotice(null);
    send.mutate({ text: t });
  }

  async function onMic() {
    setError(null); setNotice(null);
    if (!v) return;
    if (voiceMode === "sarvam") {
      if (mic === "recording" && recording.current) {
        setMic("sending");
        try {
          const blob = await recording.current.stop();
          recording.current = null;
          const form = new FormData();
          form.append("file", blob, `turn.${extensionFor(blob.type)}`);
          form.append("speak_reply", String(autoSpeak && (langCaps?.sarvam_tts ?? true)));
          const out = await api.upload<AudioTurnOut>(`/calls/${id}/audio`, form);
          setView(out.call);
          if (!out.stt.heard) setNotice("No speech was recognised; the agent asked the retailer to repeat.");
          if (out.speech_error) setNotice(`Reply shown as text: ${out.speech_error.message}`);
          if (out.speech && autoSpeak) await playClips(out.speech.clips, out.speech.mime);
        } catch (e) { setError(e); } finally { setMic("idle"); }
        return;
      }
      try { recording.current = await startRecording(); setMic("recording"); } catch (e) { setError(e); }
      return;
    }
    if (voiceMode === "browser") {
      if (mic === "listening") { stopListening.current?.(); return; }
      try {
        const { result, stop } = listenOnce(recognitionLocale(lang, v.llm_provider));
        stopListening.current = stop;
        setMic("listening");
        const heard = await result;
        setMic("idle");
        if (!heard.text) { setNotice("Didn't catch that. Try again or type the reply."); return; }
        send.mutate({ text: heard.text, stt_confidence: heard.confidence });
      } catch (e) { setMic("idle"); setError(e); }
    }
  }

  const micAvailable = !!v && !v.ended && v.state !== "CALL_INITIATED" && (
    (voiceMode === "sarvam" && (langCaps?.sarvam_stt ?? true))
    || (voiceMode === "browser" && browserRecognitionAvailable()));
  const micLabel = mic === "recording" ? "Stop and send" : mic === "listening" ? "Stop listening"
    : mic === "sending" ? "Sending…" : "Push to talk";

  return (
    <QueryView q={call}>
      {(c) => {
        const opening = c.messages.filter((m) => m.role === "agent").length === 1 && !c.ended;
        return (
          <div className="flex h-full flex-col gap-4">
            <PageHeader title={c.retailer_name}
              subtitle={<>{c.retailer_id} · simulated call started {dateTime(c.business_started_at ?? c.started_at)} business time · {c.telephony_note}</>}
              actions={<>
                <ModeBadge engine={c.llm_provider} />
                <Badge tone="neutral">Language: {languageName(c.language_current)}</Badge>
                <StatusBadge status={c.state} />
                {c.outcome && <StatusBadge status={c.outcome} />}
                {!c.ended && <Button variant="danger" disabled={end.isPending} onClick={() => end.mutate()}>End call</Button>}
              </>} />
            <StatePath call={c} />
            {c.state === "CALL_INITIATED" && (
              <Card title="The phone is ringing (simulated)">
                <div className="flex flex-wrap gap-2">
                  <Button variant="primary" onClick={() => simulate.mutate("answered")}>Retailer answers</Button>
                  <Button onClick={() => simulate.mutate("no_answer")}>No answer</Button>
                  <Button onClick={() => simulate.mutate("busy")}>Busy</Button>
                </div>
              </Card>
            )}
            <div className="grid min-h-0 flex-1 gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,2fr)_minmax(0,1.2fr)]">
              <ContextPanel call={c} />
              <section className="flex min-h-[28rem] flex-col rounded-lg border border-slate-200 bg-white">
                <header className="flex items-center justify-between border-b border-slate-100 px-4 py-2 text-sm">
                  <span className="font-semibold">Conversation</span>
                  <span className="flex items-center gap-3 text-xs text-slate-600">
                    <label className="flex items-center gap-1"><input type="checkbox" checked={showTools} onChange={(e) => setShowTools(e.target.checked)} />Tool calls</label>
                    {voiceMode !== "none" && <label className="flex items-center gap-1"><input type="checkbox" checked={autoSpeak} onChange={(e) => setAutoSpeak(e.target.checked)} />Speak replies</label>}
                  </span>
                </header>
                <div className="flex-1 space-y-3 overflow-y-auto px-4 py-3">
                  {c.messages.filter((m) => showTools || m.role === "agent" || m.role === "retailer").map((m) => <Bubble key={m.id} m={m} />)}
                  <div ref={bottom} />
                </div>
                <footer className="border-t border-slate-100 p-3">
                  {notice && <div className="mb-2 rounded bg-amber-50 px-2 py-1 text-xs text-amber-900">{notice}</div>}
                  {error !== null && <div className="mb-2"><ErrorBox error={error} /></div>}
                  {opening && voiceMode !== "none" && (
                    <div className="mb-2"><Button variant="ghost" onClick={() => void speakAgent(c)}>▶ Play the opening line</Button></div>
                  )}
                  {c.ended ? (
                    <div className="text-sm text-slate-600">This call has ended ({humanize(c.outcome)}). <Link className="text-accent-700 underline" to="/queue">Back to the queue</Link></div>
                  ) : (
                    <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); submitText(); }}>
                      <input value={text} onChange={(e) => setText(e.target.value)} disabled={c.state === "CALL_INITIATED"}
                        placeholder="Type what the retailer says (any language)…" aria-label="Retailer message"
                        className="min-w-0 flex-1 rounded-md border border-slate-300 px-3 py-2 text-sm" />
                      <Button type="submit" variant="primary" disabled={!text.trim() || send.isPending}>{send.isPending ? "…" : "Send"}</Button>
                      {micAvailable && (
                        <Button onClick={onMic} disabled={mic === "sending" || send.isPending}
                          className={cx(mic === "recording" || mic === "listening" ? "ring-2 ring-red-400" : "")}
                          title={voiceMode === "sarvam" ? "Records up to 25 s; Sarvam transcribes it" : "Uses the browser's speech recognition"}>
                          {mic === "recording" || mic === "listening" ? "■ " : "● "}{micLabel}
                        </Button>
                      )}
                    </form>
                  )}
                  <VoiceNote voiceMode={voiceMode} call={c} langSupported={langCaps} />
                </footer>
              </section>
              <OrderPanel call={c} />
            </div>
          </div>
        );
      }}
    </QueryView>
  );
}

function VoiceNote({ voiceMode, call, langSupported }: { voiceMode: string; call: CallView;
  langSupported?: VoiceCapabilities["languages"][number] }) {
  let note: string;
  if (voiceMode === "sarvam") {
    note = langSupported && !langSupported.sarvam_tts
      ? `Voice: Sarvam. Speech input works in ${languageName(call.language_current)}; replies are text only (no Sarvam voice for this language).`
      : "Voice: Sarvam speech recognition and speech output.";
  } else if (voiceMode === "browser") {
    const loc = synthesisLocale(call.language_current);
    note = `Voice: browser speech (no Sarvam key).${browserVoiceFor(loc) ? "" : ` No ${languageName(call.language_current)} voice in this browser: replies stay text.`}${call.llm_provider === "rule_based" ? " In rule-based mode Hindi is recognised in Latin script (en-IN)." : ""}`;
  } else {
    note = "Voice is off (VOICE_PROVIDER=none): type the retailer's words.";
  }
  return <p className="mt-2 text-xs text-slate-500">{note}</p>;
}

function Bubble({ m }: { m: Message }) {
  if (m.role === "tool") {
    const r = m.tool_result ?? {};
    const ok = r.ok !== false;
    return (
      <details className="ml-6 text-xs text-slate-500">
        <summary className="cursor-pointer">
          ⚙ {m.tool_name} → {ok ? "ok" : <span className="text-red-700">{String(r.error ?? "error")}</span>}
          {m.state_before !== m.state_after && m.state_after && <> · {humanize(m.state_before)} → {humanize(m.state_after)}</>}
        </summary>
        <pre className="mt-1 max-h-60 overflow-auto rounded bg-slate-50 p-2">{JSON.stringify({ args: m.tool_args, result: m.tool_result }, null, 2)}</pre>
      </details>
    );
  }
  const agent = m.role === "agent";
  const meta = m.tool_result as { template?: boolean; engine?: string; guard_trips?: unknown[]; failed?: boolean } | null;
  // In AI mode a template reply means a guard or a failure replaced the model's words; rule-based replies are
  // always templates, so nothing is marked there.
  const replaced = agent && !!meta?.engine && meta.engine !== "rule_based" && (meta.template || meta.failed);
  return (
    <div className={cx("flex", agent ? "justify-start" : "justify-end")}>
      <div className={cx("max-w-[85%] rounded-lg px-3 py-2 text-sm", agent ? "bg-slate-100 text-slate-900" : "bg-accent-600 text-white")}>
        <div className={cx("mb-0.5 text-[11px]", agent ? "text-slate-500" : "text-accent-100")}>
          {agent ? "Agent" : "Retailer"} · {languageName(m.language)}
          {m.stt_confidence !== null && ` · speech confidence ${m.stt_confidence.toFixed(2)}`}
          {replaced && ` · server's safe wording${meta?.guard_trips?.length ? ` (${meta.guard_trips.length} guard check${meta.guard_trips.length > 1 ? "s" : ""} failed)` : ""}`}
        </div>
        <div className="whitespace-pre-wrap">{m.text}</div>
        {m.english_gloss && m.english_gloss !== m.text && (
          <div className={cx("mt-1 border-t pt-1 text-xs italic", agent ? "border-slate-200 text-slate-600" : "border-accent-700 text-accent-50")}>
            English: {m.english_gloss}
          </div>
        )}
      </div>
    </div>
  );
}

function StatePath({ call }: { call: CallView }) {
  const path = [call.transitions[0]?.from, ...call.transitions.map((t) => t.to)].filter(Boolean) as string[];
  return (
    <div className="flex flex-wrap items-center gap-1 text-xs" aria-label="State path">
      {path.map((s, i) => (
        <span key={i} className="flex items-center gap-1">
          {i > 0 && <span className="text-slate-400">→</span>}
          <span className={cx("rounded px-1.5 py-0.5", i === path.length - 1 ? "bg-accent-600 text-white" : "bg-slate-100 text-slate-600")}>{humanize(s)}</span>
        </span>
      ))}
    </div>
  );
}

function ContextPanel({ call }: { call: CallView }) {
  const ctx = call.context_snapshot;
  const r = ctx.retailer as { display_name?: string; city?: string; language?: string; segment?: string;
    calling_window?: string; preferred_brands?: string[] };
  const opps = ctx.replenishment_opportunities as { sku_id: string; product: string; status: string; days_late?: number;
    suggested_qty?: number; fulfillable_qty?: number; atp?: number; confidence?: string; billing_price_inr?: string;
    last_order?: { date?: string; qty?: number }; talking_point?: string }[];
  const cross = ctx.cross_sell_candidate as { product?: string; kind?: string; trial_qty?: number; atp?: number;
    reason?: string } | null;
  const nba = ctx.nba as { action?: string; why?: string } | null;
  return (
    <div className="space-y-4 overflow-y-auto">
      <Card title="Retailer">
        {call.verified ? (
          <KeyValue items={[
            ["Store", r.display_name], ["City", r.city], ["Language", r.language], ["Segment", r.segment],
            ["Window", r.calling_window], ["Brands", r.preferred_brands?.join(", ")], ["Distributor", ctx.distributor_id],
          ]} />
        ) : (
          <p className="text-sm text-slate-600">Identity not verified yet. Until the retailer confirms who they are, the agent
            can see only the store name, and this panel holds the rest back too.</p>
        )}
      </Card>
      {call.verified && (
        <>
          <Card title="Replenishment context">
            {nba?.why && <p className="mb-3 text-xs text-slate-600">{nba.why}</p>}
            {opps.length === 0 ? <Empty>No open replenishment opportunities.</Empty> : (
              <ul className="space-y-2 text-sm">
                {opps.map((o) => (
                  <li key={o.sku_id} className="rounded border border-slate-100 p-2">
                    <div className="flex items-center justify-between gap-2"><span className="font-medium">{o.product}</span><StatusBadge status={o.status} /></div>
                    <div className="mt-0.5 text-xs text-slate-600">
                      Suggest {o.suggested_qty ?? "—"}, can supply {o.fulfillable_qty ?? "—"} (ATP {o.atp ?? "—"}) · {humanize(o.confidence)} confidence
                      {o.last_order?.date && <> · last {o.last_order.qty} on {o.last_order.date}</>}
                      {o.billing_price_inr && <> · {inr(o.billing_price_inr)} billing</>}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
          {cross?.product && (
            <Card title="One cross-sell idea">
              <p className="text-sm">{cross.product} <Badge tone="muted">{humanize(cross.kind)}</Badge></p>
              <p className="mt-1 text-xs text-slate-600">Trial {cross.trial_qty} · ATP {cross.atp}. {cross.reason}</p>
            </Card>
          )}
          <p className="text-xs text-slate-500">{ctx.data_note}</p>
        </>
      )}
    </div>
  );
}

function OrderPanel({ call }: { call: CallView }) {
  const draft = call.drafts.length ? call.drafts[call.drafts.length - 1] : null;
  return (
    <div className="space-y-4 overflow-y-auto">
      <Card title="Order draft">
        {!draft ? <Empty>No order lines yet.</Empty> : (
          <div className="space-y-2 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge status={draft.status} />
              <Badge>version {draft.version}</Badge>
              {draft.last_summary_version !== null && <Badge tone={draft.last_summary_version === draft.version ? "accent" : "warning"}>
                read back v{draft.last_summary_version}</Badge>}
            </div>
            {draft.lines.length === 0 ? <p className="text-slate-500">Empty draft.</p> : (
              <ul className="divide-y divide-slate-100">
                {draft.lines.map((l) => {
                  const inv = (l as { inventory_check?: { disclosure?: string; atp_units?: number } }).inventory_check;
                  return (
                    <li key={l.sku_id} className="py-2">
                      <div className="flex justify-between gap-2"><span>{l.quantity_units} × {l.product}</span><span className="tabular-nums">{inr(l.line_total_inr)}</span></div>
                      <div className="text-xs text-slate-500">
                        {inr(l.unit_price_inr)} each (billing price) · said: "{l.original_expression}"
                      </div>
                      {inv?.disclosure && <div className="text-xs text-slate-500">Stock: {inv.disclosure}</div>}
                    </li>
                  );
                })}
              </ul>
            )}
            <div className="flex justify-between border-t border-slate-200 pt-2 font-medium"><span>Total</span><span className="tabular-nums">{inr(draft.total_inr)}</span></div>
            <p className="text-xs text-slate-500">An order is placed only after the full read-back and a clear yes from the retailer.</p>
          </div>
        )}
      </Card>
      {call.orders.length > 0 && (
        <Card title="Confirmed orders">
          <ul className="space-y-3 text-sm">
            {call.orders.map((o) => (
              <li key={o.order_id}>
                <div className="flex items-center justify-between gap-2"><Link className="font-medium text-accent-700 hover:underline" to={`/orders?open=${o.order_id}`}>{o.order_id}</Link><StatusBadge status={o.status} /></div>
                <div className="text-xs text-slate-600">{o.lines.map((l) => `${l.quantity_units} × ${l.product}`).join("; ")}</div>
                <div className="text-xs text-slate-600">Total {inr(o.total_inr)} · draft v{o.draft_version}</div>
                {o.confirmation_quote && <div className="mt-1 text-xs text-slate-500">Retailer said: "{o.confirmation_quote}"</div>}
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
