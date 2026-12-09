import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { Prediction, PredictionPage, PredictionSummary, RunOut } from "../api/types";
import { HBarChart } from "../components/charts";
import {
  Badge, Button, Card, Drawer, ErrorBox, FilterBar, KeyValue, PageHeader, Pager, QueryView, Select, StatTile,
  StatusBadge, Table, Td, TextInput,
} from "../components/ui";
import { date, dateTime, dueText, humanize, inr, num } from "../lib/format";

const STATUSES = ["OVERDUE", "DUE_FOR_REORDER", "APPROACHING_REORDER", "INVENTORY_CONSTRAINED", "NOT_DUE", "INSUFFICIENT_DATA"];
const LIMIT = 50;

export function RunInfo({ run }: { run: RunOut | null }) {
  if (!run) return <span className="text-xs text-slate-500">No run yet</span>;
  return (
    <span className="text-xs text-slate-500">
      Run #{run.run_id} · {humanize(run.trigger)} · business date {date(run.business_date)} · {run.rule_version}
      {" · "}finished {dateTime(run.finished_at)}
    </span>
  );
}

export function ReplenishmentPage() {
  const qc = useQueryClient();
  const [filters, setFilters] = useState({ status: "", confidence: "", distributor_id: "", segment: "", brand: "", city: "" });
  const [opportunitiesOnly, setOpportunitiesOnly] = useState(true);
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState<Prediction | null>(null);
  const set = (k: keyof typeof filters) => (v: string) => { setFilters((f) => ({ ...f, [k]: v })); setOffset(0); };

  const summary = useQuery({ queryKey: ["replenishment", "summary"],
    queryFn: () => api.get<PredictionSummary>("/intelligence/replenishment/summary") });
  const page = useQuery({ queryKey: ["replenishment", "list", filters, opportunitiesOnly, offset],
    queryFn: () => api.get<PredictionPage>("/intelligence/replenishment",
      { ...filters, opportunities_only: opportunitiesOnly, limit: LIMIT, offset, sort: "due" }) });
  const run = useMutation({ mutationFn: () => api.post<RunOut>("/intelligence/replenishment/run", {}),
    onSuccess: () => qc.invalidateQueries() });

  return (
    <div>
      <PageHeader title="Replenishment intelligence"
        subtitle="For every retailer × SKU pair: the expected reorder date, a suggested quantity and what the mapped distributor can supply. Predictions are hypotheses; on a call the agent asks about stock rather than claiming to know it."
        actions={<>
          {summary.data && <RunInfo run={summary.data.run} />}
          <Button variant="primary" disabled={run.isPending} onClick={() => run.mutate()}>
            {run.isPending ? "Running…" : "Re-run predictions"}
          </Button>
        </>} />
      {run.isError && <div className="mb-3"><ErrorBox error={run.error} /></div>}
      <QueryView q={summary}>
        {(s) => (
          <div className="mb-5 grid gap-4 lg:grid-cols-[2fr_1fr]">
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <StatTile label="Approaching reorder" value={num(s.replenishment_status.APPROACHING_REORDER ?? 0)} />
              <StatTile label="Due for reorder" value={num(s.replenishment_status.DUE_FOR_REORDER ?? 0)} />
              <StatTile label="Overdue" value={num(s.replenishment_status.OVERDUE ?? 0)} tone="warning" />
              <StatTile label="Inventory-constrained" value={num(s.replenishment_status.INVENTORY_CONSTRAINED ?? 0)} tone="warning"
                hint={`${s.constrained_out_of_stock} of them have no stock at the mapped distributor`} />
              <StatTile label="Pairs scored" value={num(s.pairs)} />
              <StatTile label="Lapsed pairs" value={num(s.lapsed)} hint="Far past the expected reorder date: may have switched brands or stopped stocking" />
              <StatTile label="Fulfillable value" value={inr(s.fulfillable_value_inr)} hint="Billing value of suggested quantities the distributor can supply" />
              <StatTile label="Value blocked by stock" value={inr(s.constrained_gap_value_inr)} tone="warning" />
            </div>
            <Card title="Confidence of the predictions">
              <HBarChart data={Object.entries(s.confidence).map(([k, v]) => ({ label: humanize(k), value: v }))} valueLabel="Pairs" />
              <p className="mt-2 text-xs text-slate-500">{s.confidence_note}</p>
            </Card>
          </div>
        )}
      </QueryView>

      <Card title="Retailer × SKU predictions">
        <FilterBar>
          <Select label="Status" value={filters.status} onChange={set("status")} options={STATUSES} />
          <Select label="Confidence" value={filters.confidence} onChange={set("confidence")} options={["HIGH", "MEDIUM", "LOW"]} />
          <TextInput label="Distributor" value={filters.distributor_id} onChange={set("distributor_id")} placeholder="D003" />
          <Select label="Segment" value={filters.segment} onChange={set("segment")} options={["High", "Medium", "Low"].map((x) => ({ value: x, label: x }))} />
          <TextInput label="Brand" value={filters.brand} onChange={set("brand")} placeholder="Parachute" />
          <TextInput label="City" value={filters.city} onChange={set("city")} />
          <label className="flex items-center gap-1.5 pb-1.5 text-sm text-slate-700">
            <input type="checkbox" checked={opportunitiesOnly} onChange={(e) => { setOpportunitiesOnly(e.target.checked); setOffset(0); }} />
            Opportunities only
          </label>
        </FilterBar>
        <QueryView q={page} isEmpty={(p) => p.items.length === 0} empty="No predictions match these filters.">
          {(p) => (
            <>
              <Table head={["Retailer", "Product", "Status", "Reorder", "Suggested", "Fulfillable", "Stock", "Confidence", ""]}>
                {p.items.map((r) => (
                  <tr key={r.id} className="hover:bg-slate-50">
                    <Td><Link className="text-accent-700 hover:underline" to={`/retailers/${r.retailer_id}`}>{r.retailer_name}</Link>
                      <div className="text-xs text-slate-500">{r.retailer_id} · {r.city} · {r.segment}</div></Td>
                    <Td>{r.product}<div className="text-xs text-slate-500">{r.sku_id} · {r.distributor_id}</div></Td>
                    <Td><StatusBadge status={r.replenishment_status} />{r.is_lapsed && <div className="mt-1"><Badge tone="muted">lapsed</Badge></div>}</Td>
                    <Td>{date(r.expected_reorder_date)}<div className="text-xs text-slate-500">{dueText(r.days_until_due)}</div></Td>
                    <Td className="tabular-nums">{num(r.suggested_qty)} <span className="text-xs text-slate-500">{r.selling_unit}</span></Td>
                    <Td className="tabular-nums">{num(r.fulfillable_qty)}</Td>
                    <Td><StatusBadge status={r.stock_status} label={`${r.stock_status ?? "—"} (${num(r.atp_units)})`} />
                      {!r.inventory_fresh && <div className="mt-1"><Badge tone="warning">stale stock record</Badge></div>}</Td>
                    <Td>{humanize(r.confidence_level)}<div className="text-xs text-slate-500">{r.confidence_score ?? "—"}/100</div></Td>
                    <Td><Button variant="ghost" onClick={() => setOpen(r)}>Why?</Button></Td>
                  </tr>
                ))}
              </Table>
              <Pager total={p.total} limit={p.limit} offset={p.offset} onChange={setOffset} />
            </>
          )}
        </QueryView>
      </Card>
      <Drawer open={open !== null} onClose={() => setOpen(null)} title={open ? `${open.product} · ${open.retailer_name}` : ""}>
        {open && <PredictionDetail p={open} />}
      </Drawer>
    </div>
  );
}

export function PredictionDetail({ p }: { p: Prediction }) {
  const f = p.factors as { interval?: Record<string, unknown>; confidence?: { notes?: string[] } & Record<string, unknown>;
    inventory?: Record<string, unknown> };
  const q = p.qty_basis as { recent?: number[]; bounds?: number[]; moq?: number; flags?: string[] };
  return (
    <div className="space-y-5 text-sm">
      <p className="text-slate-800">{p.explanation}</p>
      <KeyValue items={[
        ["Status", <StatusBadge status={p.replenishment_status} />],
        ["Last order", date(p.last_order_date)],
        ["Interval", `${p.interval_days ?? "—"} days (${humanize(p.interval_method)}, ${p.n_observed_intervals} observed)`],
        ["Expected reorder", `${date(p.expected_reorder_date)} (${dueText(p.days_until_due)})`],
        ["Suggested quantity", `${num(p.suggested_qty)} ${p.selling_unit}`],
        ["Recent quantities", q.recent?.join(", ") ?? "—"],
        ["Bounds / MOQ", `${q.bounds?.join("–") ?? "—"} / ${q.moq ?? "—"}`],
        ["Fulfillable now", `${num(p.fulfillable_qty)} (distributor ATP ${num(p.atp_units)})`],
        ["Value", `${inr(p.fulfillable_value_inr)} of ${inr(p.opportunity_value_inr)}`],
        ["Confidence", `${humanize(p.confidence_level)} (${p.confidence_score ?? "—"}/100)`],
        ["Rule version", p.rule_version],
      ]} />
      {f.confidence?.notes?.length ? (
        <div>
          <h3 className="mb-1 font-medium">Confidence notes</h3>
          <ul className="list-disc space-y-0.5 pl-5 text-slate-700">{f.confidence.notes.map((n) => <li key={n}>{n}</li>)}</ul>
        </div>
      ) : null}
      {q.flags?.length ? <div><h3 className="mb-1 font-medium">Quantity flags</h3><div className="flex flex-wrap gap-1">{q.flags.map((x) => <Badge key={x} tone="warning">{x}</Badge>)}</div></div> : null}
      <details>
        <summary className="cursor-pointer text-slate-600">All factors (JSON)</summary>
        <pre className="mt-2 overflow-x-auto rounded bg-slate-50 p-3 text-xs">{JSON.stringify({ factors: p.factors, qty_basis: p.qty_basis }, null, 2)}</pre>
      </details>
    </div>
  );
}
