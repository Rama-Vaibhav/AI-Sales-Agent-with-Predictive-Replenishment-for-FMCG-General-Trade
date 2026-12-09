import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api/client";
import type { ClockState, DataQuality, IngestionRun, ProviderStatus, RunOut, VoiceCapabilities } from "../api/types";
import { ModeBadge } from "../components/Layout";
import {
  Badge, Button, Card, ErrorBox, KeyValue, PageHeader, QueryView, Select, StatusBadge, Table, Td,
} from "../components/ui";
import { date, dateTime, humanize } from "../lib/format";
import { browserRecognitionAvailable, browserVoiceFor, synthesisLocale } from "../voice/speech";
import { useVoicesVersion } from "../voice/useVoices";

export function SettingsPage() {
  const qc = useQueryClient();
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => api.get<ProviderStatus>("/system/providers") });
  const voice = useQuery({ queryKey: ["voice", "caps"], queryFn: () => api.get<VoiceCapabilities>("/voice/capabilities") });
  const clock = useQuery({ queryKey: ["clock"], queryFn: () => api.get<ClockState>("/system/clock") });
  const runs = useQuery({ queryKey: ["ingestion-runs"], queryFn: () => api.get<IngestionRun[]>("/system/ingestion-runs") });
  const intelRuns = useQuery({ queryKey: ["intelligence-runs"], queryFn: () => api.get<RunOut[]>("/intelligence/runs") });
  const [severity, setSeverity] = useState("");
  const dq = useQuery({ queryKey: ["dq", severity], queryFn: () => api.get<DataQuality>("/system/data-quality", { severity }) });
  const ingest = useMutation({ mutationFn: () => api.post("/system/ingest", {}), onSuccess: () => qc.invalidateQueries() });
  useVoicesVersion();

  return (
    <div className="space-y-4">
      <PageHeader title="Data quality and settings" subtitle="Which engines are running, the business clock, the workbook load and every data-quality issue found in it. API keys are never shown; only whether one is present." />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Providers">
          <QueryView q={providers}>
            {(p) => (
              <KeyValue items={[
                ["Conversation engine", <span className="flex items-center gap-2"><ModeBadge engine={p.llm.effective} />{p.llm.model}</span>],
                ["Configured", `${p.llm.configured} · key ${p.llm.key_present ? "present" : "not set"}`],
                ...(p.llm.fallback_reason ? [["Why the fallback", p.llm.fallback_reason]] as [string, string][] : []),
                ["Voice", `${p.voice.effective}${p.voice.stt_model ? ` (STT ${p.voice.stt_model}, TTS ${p.voice.tts_model})` : ""}`],
                ["Voice configured", `${p.voice.configured} · key ${p.voice.key_present ? "present" : "not set"}`],
                ...(p.voice.fallback_reason ? [["Why the fallback", p.voice.fallback_reason]] as [string, string][] : []),
                ["Telephony", p.telephony.note],
              ]} />
            )}
          </QueryView>
          <p className="mt-3 text-xs text-slate-500">To enable Gemini (or Claude) and Sarvam, put the keys in the project's <code>.env</code> file and restart the backend (see INSTRUCTIONS.md).</p>
        </Card>
        <ClockCard clock={clock.data} loading={clock.isPending} />
      </div>

      <Card title="Voice capability by language">
        <QueryView q={voice}>
          {(v) => (
            <>
              <Table head={["Language", "Sarvam speech-in", "Sarvam speech-out", "This browser: recognition", "This browser: voice", "Used now (in / out)"]} dense>
                {v.languages.map((l) => (
                  <tr key={l.code}>
                    <Td>{l.name} <span className="text-xs text-slate-500">{l.code}</span></Td>
                    <Td>{l.sarvam_stt ? "Yes" : <Badge tone="warning">No</Badge>}</Td>
                    <Td>{l.sarvam_tts ? "Yes" : <Badge tone="warning">No</Badge>}</Td>
                    <Td>{browserRecognitionAvailable() ? "API present" : "No"}</Td>
                    <Td>{browserVoiceFor(synthesisLocale(l.code)) ? "Yes" : "No"}</Td>
                    <Td>{l.speech_in} / {l.speech_out}</Td>
                  </tr>
                ))}
              </Table>
              <ul className="mt-2 list-disc space-y-0.5 pl-5 text-xs text-slate-600">{v.notes.map((n) => <li key={n}>{n}</li>)}</ul>
            </>
          )}
        </QueryView>
      </Card>

      <Card title="Workbook ingestion" actions={<Button disabled={ingest.isPending} onClick={() => ingest.mutate()}>{ingest.isPending ? "Loading…" : "Re-load workbook"}</Button>}>
        {ingest.isError && <ErrorBox error={ingest.error} />}
        <QueryView q={runs} isEmpty={(r) => r.length === 0}>
          {(r) => (
            <Table head={["Run", "Status", "Active", "Snapshot date", "Rows", "Errors / warnings / info", "Finished"]} dense>
              {r.map((x) => (
                <tr key={x.id}>
                  <Td>#{x.id}</Td>
                  <Td><StatusBadge status={x.status} /></Td>
                  <Td>{x.is_active ? <Badge tone="accent">active</Badge> : ""}</Td>
                  <Td>{date(x.snapshot_date)}</Td>
                  <Td className="text-xs">{Object.entries(x.row_counts).map(([k, n]) => `${k} ${n}`).join(" · ")}</Td>
                  <Td>{x.error_count} / {x.warning_count} / {x.info_count}</Td>
                  <Td>{dateTime(x.finished_at)}</Td>
                </tr>
              ))}
            </Table>
          )}
        </QueryView>
        <p className="mt-2 text-xs text-slate-500">Re-loading is idempotent: the same file (same SHA-256) is not loaded twice.</p>
      </Card>

      <Card title="Data-quality issues" actions={<Select label="" value={severity} onChange={setSeverity} options={["ERROR", "WARNING", "INFO"]} allLabel="All severities" />}>
        <QueryView q={dq} isEmpty={(d) => d.issues.length === 0} empty="No issues at this severity.">
          {(d) => (
            <Table head={["Severity", "Code", "Where", "Message"]} dense>
              {d.issues.map((i) => (
                <tr key={i.id}>
                  <Td><StatusBadge status={i.severity} /></Td>
                  <Td><code className="text-xs">{i.code}</code>{i.doc_ref && <div className="text-xs text-slate-500">{i.doc_ref}</div>}</Td>
                  <Td className="text-xs text-slate-600">{[i.sheet, i.column, i.row_ref].filter(Boolean).join(" · ")}</Td>
                  <Td className="text-sm">{i.message}</Td>
                </tr>
              ))}
            </Table>
          )}
        </QueryView>
      </Card>

      <Card title="Intelligence runs">
        <QueryView q={intelRuns} isEmpty={(r) => r.length === 0}>
          {(r) => (
            <Table head={["Run", "Kind", "Trigger", "Scope", "Business time", "Status", "Counts"]} dense>
              {r.slice(0, 30).map((x) => (
                <tr key={x.run_id}>
                  <Td>#{x.run_id}</Td>
                  <Td>{humanize(x.kind)}</Td>
                  <Td>{humanize(x.trigger)}</Td>
                  <Td>{x.scope ?? "all"}</Td>
                  <Td>{dateTime(x.business_now)}</Td>
                  <Td><StatusBadge status={x.status} /></Td>
                  <Td className="text-xs text-slate-600">{Object.entries(x.counts).filter(([, v]) => typeof v === "number").slice(0, 4).map(([k, v]) => `${k} ${v}`).join(" · ")}</Td>
                </tr>
              ))}
            </Table>
          )}
        </QueryView>
      </Card>
    </div>
  );
}

function ClockCard({ clock, loading }: { clock?: ClockState; loading: boolean }) {
  const qc = useQueryClient();
  const [mode, setMode] = useState<string>("");
  const [fixed, setFixed] = useState("2026-11-20T12:30");
  const save = useMutation({
    mutationFn: () => api.put<ClockState>("/system/clock", mode === "" ? { mode: null }
      : { mode, fixed_datetime: mode === "fixed" ? `${fixed}:00` : null }),
    onSuccess: () => qc.invalidateQueries(),
  });
  return (
    <Card title="Business clock">
      {loading || !clock ? "…" : (
        <KeyValue items={[
          ["Now (business time)", dateTime(clock.now)],
          ["Business date", date(clock.business_date)],
          ["Mode", `${clock.mode} (${humanize(clock.source)})`],
          ["Workbook snapshot", date(clock.snapshot_date)],
          ...(clock.note ? [["Note", clock.note]] as [string, string][] : []),
        ]} />
      )}
      <div className="mt-4 flex flex-wrap items-end gap-2">
        <Select label="Set mode" value={mode} onChange={setMode} allLabel="Default from .env"
          options={[{ value: "snapshot", label: "Snapshot date + real time" }, { value: "today", label: "Today" }, { value: "fixed", label: "Fixed time" }]} />
        {mode === "fixed" && (
          <label className="flex flex-col gap-0.5 text-xs text-slate-500">Fixed time (IST)
            <input type="datetime-local" value={fixed} onChange={(e) => setFixed(e.target.value)} className="rounded-md border border-slate-300 px-2 py-1.5 text-sm text-slate-800" />
          </label>
        )}
        <Button variant="primary" disabled={save.isPending} onClick={() => save.mutate()}>Apply</Button>
      </div>
      {save.isError && <div className="mt-2"><ErrorBox error={save.error} /></div>}
      <p className="mt-2 text-xs text-slate-500">Changing the clock re-runs predictions and the call queue for the new time. A fixed time such as 20 Nov 2026 12:30 makes demos repeatable.</p>
    </Card>
  );
}
