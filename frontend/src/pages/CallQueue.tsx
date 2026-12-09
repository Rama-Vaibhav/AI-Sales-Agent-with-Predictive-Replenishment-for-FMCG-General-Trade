import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { CallView, Nba, NbaSummary } from "../api/types";
import {
  Badge, Button, Card, ErrorBox, FilterBar, PageHeader, QueryView, Select, StatusBadge, Table, Tabs, Td, TextInput,
} from "../components/ui";
import { dateTime, dueText, humanize, inr, num, time } from "../lib/format";
import { RunInfo } from "./Replenishment";

export const SECTIONS = [
  { key: "call_now", label: "Call now" },
  { key: "callbacks", label: "Callbacks due" },
  { key: "scheduled", label: "Scheduled" },
  { key: "constrained", label: "Inventory-constrained" },
  { key: "service", label: "Complaints / escalations" },
  { key: "skipped", label: "Skipped" },
  { key: "no_action", label: "No action" },
] as const;
type SectionKey = (typeof SECTIONS)[number]["key"];

export function useStartCall() {
  const nav = useNavigate();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { retailer_id: string; nba_id?: number }) => api.post<CallView>("/calls", v),
    onSuccess: (call) => {
      qc.invalidateQueries();
      nav(`/calls/${call.call_id}`);
    },
  });
}

export function CallQueuePage() {
  const [section, setSection] = useState<SectionKey>("call_now");
  const [filters, setFilters] = useState({ distributor_id: "", segment: "", city: "", q: "", tier: "" });
  const [sort, setSort] = useState<"priority" | "urgency" | "value">("priority");
  const [expanded, setExpanded] = useState<number | null>(null);
  const set = (k: keyof typeof filters) => (v: string) => setFilters((f) => ({ ...f, [k]: v }));

  const summary = useQuery({ queryKey: ["nba", "summary"], queryFn: () => api.get<NbaSummary>("/intelligence/next-best-actions/summary") });
  const rows = useQuery({ queryKey: ["nba", "list", section, filters],
    queryFn: () => api.get<Nba[]>("/intelligence/next-best-actions", { section, ...filters }) });
  const start = useStartCall();

  const sorted = (rows.data ?? []).slice().sort((a, b) => {
    if (sort === "value") return Number(b.fulfillable_value_inr ?? 0) - Number(a.fulfillable_value_inr ?? 0);
    if (sort === "urgency") return minDue(a) - minDue(b);
    return (b.priority_score ?? -1) - (a.priority_score ?? -1);
  });

  return (
    <div>
      <PageHeader title="Today's intelligent call queue"
        subtitle="Every retailer's next best action at the current business time, with the reason. Only eligible rows can start a simulated call, and the server checks eligibility again when the call starts."
        actions={summary.data && <RunInfo run={summary.data.run} />} />
      {start.isError && <div className="mb-3"><ErrorBox error={start.error} /></div>}
      <Tabs active={section} onChange={(k) => { setSection(k); setExpanded(null); }}
        tabs={SECTIONS.map((s) => ({ key: s.key, label: <>{s.label} <span className="ml-1 rounded bg-slate-100 px-1.5 text-xs text-slate-600">{summary.data?.sections[s.key] ?? "…"}</span></> }))} />
      <Card>
        <FilterBar>
          <TextInput label="Search" value={filters.q} onChange={set("q")} placeholder="Retailer name or ID" />
          <TextInput label="Distributor" value={filters.distributor_id} onChange={set("distributor_id")} placeholder="D004" />
          <Select label="Segment" value={filters.segment} onChange={set("segment")} options={["High", "Medium", "Low"].map((x) => ({ value: x, label: x }))} />
          <TextInput label="City" value={filters.city} onChange={set("city")} />
          <Select label="Tier" value={filters.tier} onChange={set("tier")} options={["P1", "P2", "P3", "CB"].map((x) => ({ value: x, label: x }))} />
          <Select label="Sort by" value={sort} onChange={(v) => setSort(v as typeof sort)} allLabel={null}
            options={[{ value: "priority", label: "Priority" }, { value: "urgency", label: "Most overdue" }, { value: "value", label: "Fulfillable value" }]} />
        </FilterBar>
        <QueryView q={rows} isEmpty={(r) => r.length === 0} empty="No retailers in this section at the current business time.">
          {() => (
            <Table head={["Retailer", "Action", "Priority", "Products", "Window", "Value", "", ""]}>
              {sorted.map((n) => (
                <QueueRow key={n.id} n={n} expanded={expanded === n.id}
                  onToggle={() => setExpanded(expanded === n.id ? null : n.id)}
                  onStart={() => start.mutate({ retailer_id: n.retailer_id, nba_id: n.id })} starting={start.isPending} />
              ))}
            </Table>
          )}
        </QueryView>
      </Card>
    </div>
  );
}

function minDue(n: Nba): number {
  const d = n.opportunities.map((o) => o.days_until_due ?? 999);
  return d.length ? Math.min(...d) : 999;
}

function QueueRow({ n, expanded, onToggle, onStart, starting }: { n: Nba; expanded: boolean; onToggle: () => void;
  onStart: () => void; starting: boolean }) {
  const window = n.eligibility.G7_window as { open_now?: boolean } | undefined;
  return (
    <>
      <tr className="hover:bg-slate-50">
        <Td><Link className="font-medium text-accent-700 hover:underline" to={`/retailers/${n.retailer_id}`}>{n.retailer_name}</Link>
          <div className="text-xs text-slate-500">{n.retailer_id} · {n.city} · {n.segment} · {n.preferred_language}</div></Td>
        <Td><StatusBadge status={n.action} />
          <div className="mt-1 text-xs text-slate-500">{n.objectives.map(humanize).join(", ")}</div></Td>
        <Td className="tabular-nums">{n.priority_tier ?? "—"} {n.priority_score !== null && <span className="text-slate-500">({n.priority_score})</span>}</Td>
        <Td>
          <ul className="space-y-0.5">
            {n.opportunities.slice(0, 3).map((o) => (
              <li key={o.prediction_id} className="text-xs">
                <span className="text-slate-800">{o.product}</span>{" "}
                <span className="text-slate-500">{dueText(o.days_until_due)} · {num(o.fulfillable_qty)}/{num(o.suggested_qty)} · {humanize(o.confidence_level)}</span>
                {o.fulfillable_qty === 0 && <> <Badge tone="critical">out of stock</Badge></>}
              </li>
            ))}
            {n.opportunities.length > 3 && <li className="text-xs text-slate-500">+{n.opportunities.length - 3} more</li>}
            {n.cross_sell && <li className="text-xs text-slate-500">Cross-sell idea: {n.cross_sell.source_label}</li>}
          </ul>
        </Td>
        <Td>{n.contact_window ?? "—"}
          <div className="text-xs text-slate-500">{window?.open_now ? "open now" : n.recommended_contact_at ? `next ${time(n.recommended_contact_at)}` : ""}</div></Td>
        <Td className="tabular-nums">{inr(n.fulfillable_value_inr)}</Td>
        <Td><Button variant="ghost" onClick={onToggle}>{expanded ? "Hide" : "Why?"}</Button></Td>
        <Td>{n.can_start_call && <Button variant="primary" disabled={starting} onClick={onStart}>Start simulated call</Button>}</Td>
      </tr>
      {expanded && (
        <tr className="bg-slate-50">
          <td colSpan={8} className="px-3 py-3">
            <NbaExplanation n={n} />
          </td>
        </tr>
      )}
    </>
  );
}

export function NbaExplanation({ n }: { n: Nba }) {
  const checks = Object.entries(n.eligibility).filter(([k]) => /^G\d/.test(k)) as [string, Record<string, unknown>][];
  const score = n.score_breakdown as Record<string, { points?: number; value?: number; weight?: number } | number | string>;
  return (
    <div className="grid gap-4 text-sm md:grid-cols-3">
      <div className="md:col-span-3 text-slate-800">{n.explanation}</div>
      <div>
        <h4 className="mb-1 text-xs font-semibold uppercase text-slate-500">Eligibility checks</h4>
        <ul className="space-y-1">
          {checks.map(([k, v]) => (
            <li key={k} className="text-xs">
              <Badge tone={v.passed === false ? "warning" : "neutral"}>{k.replace(/^G\d_/, "").replace(/_/g, " ")}</Badge>{" "}
              <span className="text-slate-600">{String(v.detail ?? (v.window ? `window ${v.window}, ${v.open_now ? "open" : "closed"} now` : ""))}</span>
            </li>
          ))}
        </ul>
        {n.exclusion_reasons.length > 0 && <p className="mt-2 text-xs text-amber-800">Excluded: {n.exclusion_reasons.join("; ")}</p>}
      </div>
      <div>
        <h4 className="mb-1 text-xs font-semibold uppercase text-slate-500">Priority score</h4>
        <ul className="space-y-0.5 text-xs text-slate-700">
          {Object.entries(score).filter(([, v]) => typeof v === "object" && v && "points" in v).map(([k, v]) => {
            const x = v as { points?: number; value?: number; weight?: number };
            return <li key={k}>{humanize(k)}: <span className="tabular-nums">{x.points}</span>{x.weight !== undefined && <span className="text-slate-500"> (value {x.value} × weight {x.weight})</span>}</li>;
          })}
          {typeof score.total === "number" && <li className="font-medium">Total: {score.total}</li>}
        </ul>
      </div>
      <div>
        <h4 className="mb-1 text-xs font-semibold uppercase text-slate-500">Products</h4>
        <ul className="space-y-0.5 text-xs text-slate-700">
          {n.opportunities.map((o) => (
            <li key={o.prediction_id}>{o.product}: {humanize(o.replenishment_status)}, suggest {num(o.suggested_qty)}, can supply {num(o.fulfillable_qty)} (ATP {num(o.atp_units)}){!o.inventory_fresh && " · stale stock record"}</li>
          ))}
        </ul>
        {n.cross_sell && <p className="mt-2 text-xs text-slate-600">Cross-sell: {n.cross_sell.talking_point} ({n.cross_sell.rationale})</p>}
        <p className="mt-2 text-xs text-slate-500">Generated {dateTime(n.generated_at)} · expires {dateTime(n.expires_at)}</p>
      </div>
    </div>
  );
}
