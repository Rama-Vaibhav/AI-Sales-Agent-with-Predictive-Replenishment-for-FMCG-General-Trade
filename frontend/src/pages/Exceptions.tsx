import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { Callback, CaseRow, DncView, Feedback, Insight } from "../api/types";
import { Badge, Button, Card, ErrorBox, PageHeader, QueryView, StatusBadge, Table, Tabs, Td } from "../components/ui";
import { dateTime, humanize } from "../lib/format";

type Tab = "callbacks" | "complaints" | "escalations" | "dnc" | "insights" | "feedback";

function RetailerLink({ id, name }: { id: string; name?: string }) {
  return <Link className="text-accent-700 hover:underline" to={`/retailers/${id}`}>{name ?? id}<span className="ml-1 text-xs text-slate-500">{id}</span></Link>;
}

function CallLink({ id }: { id: string | null }) {
  return id ? <Link className="text-accent-700 hover:underline" to={`/calls/${id}`}>Call</Link> : <span className="text-slate-400">—</span>;
}

function useSetStatus(kind: "callbacks" | "complaints" | "escalations") {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { id: number; status: string; note?: string }) =>
      api.patch(`/exceptions/${kind}/${v.id}`, { status: v.status, note: v.note ?? null }),
    onSuccess: () => qc.invalidateQueries(),
  });
}

export function ExceptionsPage() {
  const [tab, setTab] = useState<Tab>("callbacks");
  return (
    <div>
      <PageHeader title="Exceptions"
        subtitle="Everything the agent handed over instead of selling: callbacks, complaints, requests for a person, do-not-call requests, and what retailers told us about the market. Open complaints and pending hand-overs keep a retailer out of the call queue." />
      <Tabs active={tab} onChange={setTab} tabs={[
        { key: "callbacks", label: "Callbacks" }, { key: "complaints", label: "Complaints" },
        { key: "escalations", label: "Escalations" }, { key: "dnc", label: "Do-not-call" },
        { key: "insights", label: "Market insights" }, { key: "feedback", label: "Suggestion feedback" },
      ]} />
      <Card>
        {tab === "callbacks" && <Callbacks />}
        {tab === "complaints" && <Cases kind="complaints" />}
        {tab === "escalations" && <Cases kind="escalations" />}
        {tab === "dnc" && <Dnc />}
        {tab === "insights" && <Insights />}
        {tab === "feedback" && <FeedbackTab />}
      </Card>
    </div>
  );
}

function Callbacks() {
  const q = useQuery({ queryKey: ["exceptions", "callbacks"], queryFn: () => api.get<Callback[]>("/exceptions/callbacks") });
  const set = useSetStatus("callbacks");
  return (
    <>
      {set.isError && <ErrorBox error={set.error} />}
      <QueryView q={q} isEmpty={(r) => r.length === 0} empty="No callbacks requested yet.">
        {(rows) => (
          <Table head={["Retailer", "Scheduled for", "Requested", "Status", "Reason", "", ""]}>
            {rows.map((c) => (
              <tr key={c.id}>
                <Td><RetailerLink id={c.retailer_id} name={c.retailer_name} /></Td>
                <Td>{dateTime(c.scheduled_for)}</Td>
                <Td className="text-xs text-slate-600">{c.requested_text ?? "—"}</Td>
                <Td><StatusBadge status={c.status} /></Td>
                <Td className="text-xs text-slate-600">{c.reason ?? "—"}</Td>
                <Td><CallLink id={c.call_id} /></Td>
                <Td>{c.status === "PENDING" && (
                  <div className="flex gap-1">
                    <Button onClick={() => set.mutate({ id: c.id, status: "DONE" })}>Done</Button>
                    <Button variant="ghost" onClick={() => set.mutate({ id: c.id, status: "CANCELLED" })}>Cancel</Button>
                  </div>
                )}</Td>
              </tr>
            ))}
          </Table>
        )}
      </QueryView>
    </>
  );
}

function Cases({ kind }: { kind: "complaints" | "escalations" }) {
  const q = useQuery({ queryKey: ["exceptions", kind], queryFn: () => api.get<CaseRow[]>(`/exceptions/${kind}`) });
  const set = useSetStatus(kind);
  return (
    <>
      {set.isError && <ErrorBox error={set.error} />}
      <QueryView q={q} isEmpty={(r) => r.length === 0} empty={kind === "complaints" ? "No complaints recorded." : "No escalations."}>
        {(rows) => (
          <Table head={["Retailer", kind === "complaints" ? "Category" : "Reason", "Details", "Status", "Raised", "", ""]}>
            {rows.map((c) => (
              <tr key={c.id}>
                <Td><RetailerLink id={c.retailer_id} name={c.retailer_name} /></Td>
                <Td>{humanize(c.category ?? c.reason)}</Td>
                <Td className="max-w-md text-xs text-slate-600">{c.description ?? c.details ?? "—"}
                  {c.related_order_ref && <div>Order: {c.related_order_ref}</div>}
                  {c.resolution_note && <div className="text-good-text">Resolution: {c.resolution_note}</div>}</Td>
                <Td><StatusBadge status={c.status} /></Td>
                <Td>{dateTime(c.business_at ?? c.created_at)}</Td>
                <Td><CallLink id={c.call_id} /></Td>
                <Td>{c.status === "OPEN" && <Button onClick={() => {
                  const note = window.prompt("Resolution note (optional)") ?? undefined;
                  set.mutate({ id: c.id, status: "RESOLVED", note });
                }}>Resolve</Button>}</Td>
              </tr>
            ))}
          </Table>
        )}
      </QueryView>
    </>
  );
}

function Dnc() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["exceptions", "dnc"], queryFn: () => api.get<DncView>("/exceptions/dnc") });
  const clear = useMutation({ mutationFn: (v: { id: string; reason: string }) =>
    api.post(`/exceptions/dnc/${v.id}/clear`, { reason: v.reason }), onSuccess: () => qc.invalidateQueries() });
  return (
    <QueryView q={q}>
      {(d) => (
        <div className="space-y-5">
          {clear.isError && <ErrorBox error={clear.error} />}
          <p className="text-xs text-slate-500">{d.note}</p>
          <div>
            <h3 className="mb-2 text-sm font-semibold">Currently do-not-call ({d.effective.filter((x) => x.is_dnc).length})</h3>
            <Table head={["Retailer", "Source", "Since", "Reason", ""]} dense>
              {d.effective.filter((x) => x.is_dnc).map((x) => (
                <tr key={x.retailer_id}>
                  <Td><RetailerLink id={x.retailer_id} name={x.retailer_name} /></Td>
                  <Td><Badge tone="critical">{humanize(x.source)}</Badge></Td>
                  <Td>{dateTime(x.since)}</Td>
                  <Td className="text-xs text-slate-600">{x.reason ?? "—"}</Td>
                  <Td><Button variant="ghost" onClick={() => {
                    const reason = window.prompt(`Clear do-not-call for ${x.retailer_id}? Only do this if the retailer asked to be called again. Reason:`);
                    if (reason?.trim()) clear.mutate({ id: x.retailer_id, reason: reason.trim() });
                  }}>Clear…</Button></Td>
                </tr>
              ))}
            </Table>
          </div>
          <div>
            <h3 className="mb-2 text-sm font-semibold">Registry (append-only history)</h3>
            <Table head={["When", "Retailer", "Change", "Source", "Reason", ""]} dense>
              {d.registry.slice().reverse().map((x) => (
                <tr key={x.id}>
                  <Td>{dateTime(x.created_at)}</Td>
                  <Td><RetailerLink id={x.retailer_id} name={x.retailer_name} /></Td>
                  <Td>{x.is_dnc ? <Badge tone="critical">set</Badge> : <Badge>cleared</Badge>}</Td>
                  <Td>{humanize(x.source)}</Td>
                  <Td className="text-xs text-slate-600">{x.reason ?? "—"}</Td>
                  <Td><CallLink id={x.call_id} /></Td>
                </tr>
              ))}
            </Table>
          </div>
        </div>
      )}
    </QueryView>
  );
}

function Insights() {
  const q = useQuery({ queryKey: ["exceptions", "insights"], queryFn: () => api.get<Insight[]>("/exceptions/insights") });
  return (
    <QueryView q={q} isEmpty={(r) => r.length === 0} empty="No market insights recorded yet.">
      {(rows) => (
        <Table head={["When", "Retailer", "Type", "What they said", ""]}>
          {rows.map((i) => (
            <tr key={i.id}>
              <Td>{dateTime(i.created_at)}</Td>
              <Td><RetailerLink id={i.retailer_id} name={i.retailer_name} /></Td>
              <Td>{humanize(i.insight_type)}</Td>
              <Td className="max-w-lg text-sm">{i.text}</Td>
              <Td><CallLink id={i.call_id} /></Td>
            </tr>
          ))}
        </Table>
      )}
    </QueryView>
  );
}

function FeedbackTab() {
  const q = useQuery({ queryKey: ["exceptions", "feedback"], queryFn: () => api.get<Feedback[]>("/exceptions/feedback") });
  return (
    <QueryView q={q} isEmpty={(r) => r.length === 0} empty="No reactions to suggestions recorded yet.">
      {(rows) => (
        <Table head={["When", "Retailer", "SKU", "Suggestion", "Reaction", "Note", ""]}>
          {rows.map((f) => (
            <tr key={f.id}>
              <Td>{dateTime(f.created_at)}</Td>
              <Td><RetailerLink id={f.retailer_id} name={f.retailer_name} /></Td>
              <Td>{f.sku_id}</Td>
              <Td>{humanize(f.kind)}</Td>
              <Td><Badge tone={f.outcome === "ACCEPTED" ? "good" : "neutral"}>{humanize(f.outcome)}</Badge></Td>
              <Td className="text-xs text-slate-600">{f.note ?? "—"}</Td>
              <Td><CallLink id={f.call_id} /></Td>
            </tr>
          ))}
        </Table>
      )}
    </QueryView>
  );
}
