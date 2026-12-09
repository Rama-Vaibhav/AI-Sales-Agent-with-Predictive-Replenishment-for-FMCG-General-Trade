import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/client";
import type {
  CallListItem, InventoryRow, Nba, Order, Retailer, RetailerDetail, RetailerHistory, RetailerIntelligence,
} from "../api/types";
import {
  Badge, Card, FilterBar, KeyValue, PageHeader, QueryView, Select, StatusBadge, Table, Td, TextInput,
} from "../components/ui";
import { date, dateTime, dueText, humanize, inr, num } from "../lib/format";
import { ENGINE_NAMES } from "../components/Layout";
import { NbaExplanation, useStartCall } from "./CallQueue";

export function RetailerListPage() {
  const [f, setF] = useState({ q: "", segment: "", city: "", distributor_id: "", dnc: "" });
  const set = (k: keyof typeof f) => (v: string) => setF((x) => ({ ...x, [k]: v }));
  const list = useQuery({ queryKey: ["retailers", f], queryFn: () => api.get<Retailer[]>("/retailers", {
    ...f, dnc: f.dnc === "" ? undefined : f.dnc === "yes" }) });
  return (
    <div>
      <PageHeader title="Retailer 360" subtitle="Pick a retailer to see their profile, purchases, predictions, next best action, distributor stock, calls and orders." />
      <Card>
        <FilterBar>
          <TextInput label="Search" value={f.q} onChange={set("q")} placeholder="Name or ID" />
          <Select label="Segment" value={f.segment} onChange={set("segment")} options={["High", "Medium", "Low"].map((x) => ({ value: x, label: x }))} />
          <TextInput label="City" value={f.city} onChange={set("city")} />
          <TextInput label="Distributor" value={f.distributor_id} onChange={set("distributor_id")} />
          <Select label="Do not call" value={f.dnc} onChange={set("dnc")} options={[{ value: "yes", label: "DNC only" }, { value: "no", label: "Callable only" }]} />
        </FilterBar>
        <QueryView q={list} isEmpty={(r) => r.length === 0} empty="No retailers match.">
          {(rows) => (
            <Table head={["Retailer", "City", "Segment", "Outlet", "Language", "Distributor", "Window", ""]}>
              {rows.map((r) => (
                <tr key={r.retailer_id} className="hover:bg-slate-50">
                  <Td><Link className="font-medium text-accent-700 hover:underline" to={`/retailers/${r.retailer_id}`}>{r.name}</Link>
                    <div className="text-xs text-slate-500">{r.retailer_id}</div></Td>
                  <Td>{r.city}, {r.state}</Td>
                  <Td>{r.segment}</Td>
                  <Td>{r.outlet_type}</Td>
                  <Td>{r.preferred_language}</Td>
                  <Td>{r.distributor_id}</Td>
                  <Td>{r.calling_window}</Td>
                  <Td>{r.dnc && <Badge tone="critical">DNC</Badge>}</Td>
                </tr>
              ))}
            </Table>
          )}
        </QueryView>
      </Card>
    </div>
  );
}

export function RetailerPage() {
  const { id = "" } = useParams();
  const detail = useQuery({ queryKey: ["retailer", id], queryFn: () => api.get<RetailerDetail>(`/retailers/${id}`) });
  const intel = useQuery({ queryKey: ["retailer", id, "intel"], queryFn: () => api.get<RetailerIntelligence>(`/intelligence/retailers/${id}`) });
  const history = useQuery({ queryKey: ["retailer", id, "history"], queryFn: () => api.get<RetailerHistory>(`/retailers/${id}/history`) });
  const calls = useQuery({ queryKey: ["retailer", id, "calls"], queryFn: () => api.get<CallListItem[]>(`/retailers/${id}/calls`) });
  const orders = useQuery({ queryKey: ["retailer", id, "orders"], queryFn: () => api.get<Order[]>(`/retailers/${id}/orders`) });
  const dist = detail.data?.distributor.distributor_id;
  const stock = useQuery({ queryKey: ["distributor", dist, "inventory"], enabled: !!dist,
    queryFn: () => api.get<InventoryRow[]>(`/distributors/${dist}/inventory`) });
  const start = useStartCall();

  return (
    <QueryView q={detail}>
      {(r) => {
        const nba: Nba | null = intel.data?.next_best_action ?? null;
        const skus = new Set((history.data?.rows ?? []).map((x) => x.sku_id));
        return (
          <div className="space-y-4">
            <PageHeader title={r.name}
              subtitle={<>{r.retailer_id} · {r.outlet_type} · {r.city}, {r.state} · {r.segment} segment</>}
              actions={<>
                {r.dnc.is_dnc && <Badge tone="critical">Do not call</Badge>}
                {nba?.can_start_call && <button className="rounded-md bg-accent-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-accent-700"
                  disabled={start.isPending} onClick={() => start.mutate({ retailer_id: r.retailer_id, nba_id: nba.id })}>Start simulated call</button>}
              </>} />
            <div className="grid gap-4 lg:grid-cols-3">
              <Card title="Profile and preferences">
                <KeyValue items={[
                  ["Distributor", `${r.distributor.distributor_id} · ${r.distributor.display_name}`],
                  ["Language", r.preferences.preferred_language],
                  ["Calling window", r.preferences.calling_window],
                  ["Preferred brands", r.preferences.preferred_brands.join(", ")],
                  ["Orders about every", `${r.preferences.purchase_frequency_days} days (workbook)`],
                  ["Typical order", inr(r.preferences.typical_order_value_inr)],
                  ["Est. monthly sales", inr(r.est_monthly_sales_inr)],
                  ["Cross-sell label", r.preferences.cross_sell_label],
                ]} />
              </Card>
              <Card title="Do-not-call">
                <KeyValue items={[
                  ["Status", r.dnc.is_dnc ? <Badge tone="critical">DNC</Badge> : <Badge>Callable</Badge>],
                  ["Source", r.dnc.source ? humanize(r.dnc.source) : "—"],
                  ["Since", dateTime(r.dnc.since)],
                  ["Reason", r.dnc.reason ?? "—"],
                  ["Workbook flag", r.preferences.dnc_flag_in_workbook ? "Yes" : "No"],
                ]} />
                {r.dnc_history.length > 0 && (
                  <ul className="mt-3 space-y-1 text-xs text-slate-600">
                    {r.dnc_history.map((h, i) => <li key={i}>{dateTime(h.created_at)}: {h.is_dnc ? "set" : "cleared"} ({humanize(h.source)}){h.reason ? `: ${h.reason}` : ""}</li>)}
                  </ul>
                )}
              </Card>
              <Card title="Next best action">
                {intel.isPending ? "…" : nba ? (
                  <div className="space-y-2 text-sm">
                    <div className="flex flex-wrap gap-2"><StatusBadge status={nba.action} /><Badge>{nba.priority_tier ?? "—"}</Badge>
                      {nba.can_start_call ? <Badge tone="accent">eligible now</Badge> : <Badge tone="muted">not callable now</Badge>}</div>
                    <p className="text-slate-700">{nba.explanation}</p>
                  </div>
                ) : <span className="text-sm text-slate-500">No current action.</span>}
                {intel.data?.snapshot && (() => {
                  const sn = intel.data.snapshot;
                  return <p className="mt-3 text-xs text-slate-500">{sn.opportunity_count} replenishment opportunities ({sn.overdue_count} overdue,
                    {" "}{sn.due_count} due, {sn.constrained_count} stock-constrained) · {inr(sn.fulfillable_value_inr)} fulfillable now</p>;
                })()}
              </Card>
            </div>
            {nba && <Card title="Why this action"><NbaExplanation n={nba} /></Card>}

            <Card title="Replenishment predictions">
              <QueryView q={intel} isEmpty={(x) => x.predictions.length === 0}>
                {(x) => (
                  <Table head={["Product", "Status", "Last order", "Interval", "Reorder", "Suggested", "Can supply", "Confidence"]}>
                    {x.predictions.map((p) => (
                      <tr key={p.id}>
                        <Td>{p.product}<div className="text-xs text-slate-500">{p.sku_id}</div></Td>
                        <Td><StatusBadge status={p.replenishment_status} /></Td>
                        <Td>{date(p.last_order_date)}</Td>
                        <Td>{p.interval_days ?? "—"} d</Td>
                        <Td>{date(p.expected_reorder_date)}<div className="text-xs text-slate-500">{dueText(p.days_until_due)}</div></Td>
                        <Td className="tabular-nums">{num(p.suggested_qty)}</Td>
                        <Td className="tabular-nums">{num(p.fulfillable_qty)}</Td>
                        <Td>{humanize(p.confidence_level)}</Td>
                      </tr>
                    ))}
                  </Table>
                )}
              </QueryView>
              {intel.data && intel.data.assortment_opportunities.length > 0 && (
                <div className="mt-4">
                  <h3 className="mb-1 text-sm font-medium">Assortment ideas</h3>
                  <ul className="space-y-1 text-sm text-slate-700">
                    {intel.data.assortment_opportunities.map((a) => (
                      <li key={a.id}>#{a.rank} {a.product} <Badge tone="muted">{humanize(a.kind)}</Badge> <span className="text-slate-500">{a.rationale}</span></li>
                    ))}
                  </ul>
                </div>
              )}
            </Card>

            <div className="grid gap-4 lg:grid-cols-2">
              <Card title="Purchase history (workbook)">
                <QueryView q={history} isEmpty={(h) => h.rows.length === 0}>
                  {(h) => (
                    <>
                      <Table head={["Product", "Last order", "Last qty", "Prev. qty", "Avg/month", "Price"]} dense>
                        {h.rows.map((x) => (
                          <tr key={x.transaction_id}>
                            <Td>{x.product_name} {x.pack_size}<div className="text-xs text-slate-500">{x.sku_id}</div></Td>
                            <Td>{date(x.order_date)}</Td>
                            <Td className="tabular-nums">{x.last_order_qty}</Td>
                            <Td className="tabular-nums">{x.previous_order_qty ?? "—"}</Td>
                            <Td className="tabular-nums">{x.avg_monthly_qty ?? "—"}</Td>
                            <Td className="tabular-nums">{inr(x.billing_price_inr)}</Td>
                          </tr>
                        ))}
                      </Table>
                      {h.events.length > 0 && (
                        <div className="mt-3">
                          <h3 className="mb-1 text-xs font-semibold uppercase text-slate-500">Timeline</h3>
                          <ol className="space-y-0.5 text-xs text-slate-600">
                            {h.events.slice().sort((a, b) => b.event_date.localeCompare(a.event_date)).map((e) => (
                              <li key={e.id}>{date(e.event_date)} · {e.sku_id} × {e.quantity_units} <span className="text-slate-400">({humanize(e.source)})</span></li>
                            ))}
                          </ol>
                        </div>
                      )}
                      <p className="mt-2 text-xs text-slate-500">{h.note}</p>
                    </>
                  )}
                </QueryView>
              </Card>
              <Card title={`Stock at ${dist ?? "distributor"} for their products`}>
                <QueryView q={stock} isEmpty={(s) => s.filter((x) => skus.has(x.sku_id)).length === 0}>
                  {(s) => (
                    <Table head={["SKU", "Status", "Available (ATP)", "Snapshot", "Reserved", "Record"]} dense>
                      {s.filter((x) => skus.has(x.sku_id)).map((x) => (
                        <tr key={x.sku_id}>
                          <Td>{x.sku_id}</Td>
                          <Td><StatusBadge status={x.stock_status} /></Td>
                          <Td className="tabular-nums">{x.atp_units}</Td>
                          <Td className="tabular-nums">{x.snapshot_units}</Td>
                          <Td className="tabular-nums">{x.reserved_units}</Td>
                          <Td>{x.is_fresh ? date(x.snapshot_date) : <Badge tone="warning">{humanize(x.freshness)}</Badge>}</Td>
                        </tr>
                      ))}
                    </Table>
                  )}
                </QueryView>
              </Card>
            </div>

            <div className="grid gap-4 lg:grid-cols-2">
              <Card title="Calls">
                <QueryView q={calls} isEmpty={(c) => c.length === 0} empty="No simulated calls yet.">
                  {(c) => (
                    <Table head={["Started", "State", "Outcome", "Engine", "Turns", ""]} dense>
                      {c.map((x) => (
                        <tr key={x.call_id}>
                          <Td>{dateTime(x.business_started_at ?? x.started_at)}</Td>
                          <Td>{humanize(x.state)}</Td>
                          <Td><StatusBadge status={x.outcome} /></Td>
                          <Td>{ENGINE_NAMES[x.llm_provider] ?? x.llm_provider}</Td>
                          <Td>{x.turns}</Td>
                          <Td><Link className="text-accent-700 hover:underline" to={`/calls/${x.call_id}`}>Transcript</Link></Td>
                        </tr>
                      ))}
                    </Table>
                  )}
                </QueryView>
              </Card>
              <Card title="Orders">
                <QueryView q={orders} isEmpty={(o) => o.length === 0} empty="No orders yet.">
                  {(o) => (
                    <Table head={["Order", "Status", "Lines", "Total", "Confirmed"]} dense>
                      {o.map((x) => (
                        <tr key={x.order_id}>
                          <Td><Link className="text-accent-700 hover:underline" to={`/orders?open=${x.order_id}`}>{x.order_id}</Link></Td>
                          <Td><StatusBadge status={x.status} /></Td>
                          <Td>{x.lines.map((l) => `${l.quantity_units} × ${l.product}`).join("; ")}</Td>
                          <Td className="tabular-nums">{inr(x.total_inr)}</Td>
                          <Td>{dateTime(x.confirmed_at)}</Td>
                        </tr>
                      ))}
                    </Table>
                  )}
                </QueryView>
              </Card>
            </div>
          </div>
        );
      }}
    </QueryView>
  );
}
