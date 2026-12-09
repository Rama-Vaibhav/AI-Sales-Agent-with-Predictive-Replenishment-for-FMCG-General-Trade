import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { DraftSummary, Order } from "../api/types";
import {
  Button, Card, ErrorBox, KeyValue, PageHeader, QueryView, StatusBadge, Table, Tabs, Td,
} from "../components/ui";
import { date, dateTime, inr } from "../lib/format";

type Tab = "CONFIRMED" | "CANCELLED" | "DRAFTS";

export function downloadJson(name: string, data: unknown) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

export function OrdersPage() {
  const [params, setParams] = useSearchParams();
  const openId = params.get("open");
  const [tab, setTab] = useState<Tab>("CONFIRMED");
  const orders = useQuery({ queryKey: ["orders", tab], enabled: tab !== "DRAFTS",
    queryFn: () => api.get<Order[]>("/orders", { status: tab }) });
  const drafts = useQuery({ queryKey: ["drafts"], enabled: tab === "DRAFTS",
    queryFn: () => api.get<DraftSummary[]>("/orders/drafts") });

  return (
    <div>
      <PageHeader title="Orders"
        subtitle="Orders are created only from a confirmed read-back on a call. Each one keeps the retailer's exact words of confirmation, the draft version they confirmed, and billing prices."
        actions={orders.data && orders.data.length > 0 && tab !== "DRAFTS" &&
          <Button onClick={() => downloadJson(`orders-${tab.toLowerCase()}.json`, orders.data)}>Export JSON</Button>} />
      <Tabs active={tab} onChange={setTab} tabs={[{ key: "CONFIRMED", label: "Confirmed" }, { key: "CANCELLED", label: "Cancelled" }, { key: "DRAFTS", label: "Drafts" }]} />
      {tab === "DRAFTS" ? (
        <Card>
          <QueryView q={drafts} isEmpty={(d) => d.length === 0} empty="No drafts yet.">
            {(d) => (
              <Table head={["Draft", "Retailer", "Status", "Version", "Read back", "Lines", "Total", "Updated", "Call"]}>
                {d.map((x) => (
                  <tr key={x.id}>
                    <Td>#{x.id}</Td>
                    <Td><Link className="text-accent-700 hover:underline" to={`/retailers/${x.retailer_id}`}>{x.retailer_id}</Link></Td>
                    <Td><StatusBadge status={x.status} /></Td>
                    <Td>v{x.version}</Td>
                    <Td>{x.last_summary_version ? `v${x.last_summary_version}` : "—"}</Td>
                    <Td>{x.items.map((i) => `${i.quantity_units} × ${i.product ?? i.sku_id}`).join("; ") || "—"}</Td>
                    <Td className="tabular-nums">{inr(x.total_inr)}</Td>
                    <Td>{dateTime(x.updated_at)}</Td>
                    <Td>{x.call_id && <Link className="text-accent-700 hover:underline" to={`/calls/${x.call_id}`}>Open</Link>}</Td>
                  </tr>
                ))}
              </Table>
            )}
          </QueryView>
        </Card>
      ) : (
        <Card>
          <QueryView q={orders} isEmpty={(o) => o.length === 0} empty={tab === "CONFIRMED" ? "No confirmed orders yet. Place one on a simulated call." : "No cancelled orders."}>
            {(o) => (
              <Table head={["Order", "Retailer", "Distributor", "Lines", "Total", "Business date", "Confirmed", ""]}>
                {o.map((x) => (
                  <OrderRow key={x.order_id} o={x} open={openId === x.order_id}
                    onToggle={() => setParams(openId === x.order_id ? {} : { open: x.order_id })} />
                ))}
              </Table>
            )}
          </QueryView>
        </Card>
      )}
    </div>
  );
}

function OrderRow({ o, open, onToggle }: { o: Order; open: boolean; onToggle: () => void }) {
  const qc = useQueryClient();
  const [reason, setReason] = useState("");
  const cancel = useMutation({ mutationFn: () => api.post<Order>(`/orders/${o.order_id}/cancel`, { reason }),
    onSuccess: () => qc.invalidateQueries() });
  return (
    <>
      <tr className="hover:bg-slate-50">
        <Td className="font-medium">{o.order_id}<div className="mt-0.5"><StatusBadge status={o.status} /></div></Td>
        <Td><Link className="text-accent-700 hover:underline" to={`/retailers/${o.retailer_id}`}>{o.retailer_name}</Link><div className="text-xs text-slate-500">{o.retailer_id}</div></Td>
        <Td>{o.distributor_id}</Td>
        <Td>{o.lines.map((l) => `${l.quantity_units} × ${l.product}`).join("; ")}</Td>
        <Td className="tabular-nums">{inr(o.total_inr)}</Td>
        <Td>{date(o.business_date)}</Td>
        <Td>{dateTime(o.confirmed_at)}</Td>
        <Td><Button variant="ghost" onClick={onToggle}>{open ? "Hide" : "Details"}</Button></Td>
      </tr>
      {open && (
        <tr className="bg-slate-50">
          <td colSpan={8} className="px-3 py-3">
            <div className="grid gap-4 md:grid-cols-2">
              <div>
                <Table head={["Product", "Qty", "Unit price", "Line total", "Retailer said"]} dense>
                  {o.lines.map((l) => (
                    <tr key={l.sku_id}>
                      <Td>{l.product}<div className="text-xs text-slate-500">{l.sku_id} · {l.pack}</div></Td>
                      <Td className="tabular-nums">{l.quantity_units} {l.unit}</Td>
                      <Td className="tabular-nums">{inr(l.unit_price_inr)}</Td>
                      <Td className="tabular-nums">{inr(l.line_total_inr)}</Td>
                      <Td className="text-xs text-slate-600">{l.original_expression ?? "—"}</Td>
                    </tr>
                  ))}
                </Table>
                <p className="mt-2 text-xs text-slate-500">{o.price_basis} · {o.data_note}</p>
              </div>
              <div className="space-y-3">
                <KeyValue items={[
                  ["Confirmation", o.confirmation_quote ? `"${o.confirmation_quote}"` : "—"],
                  ["Confirmed by", o.confirmed_by],
                  ["Draft version", `v${o.draft_version} (draft #${o.draft_id})`],
                  ["Stock basis", o.inventory_basis],
                  ["Idempotency key", <code className="text-xs">{o.idempotency_key}</code>],
                  ["Call", o.call_id ? <Link className="text-accent-700 hover:underline" to={`/calls/${o.call_id}`}>Open transcript</Link> : "—"],
                  ...(o.cancelled_at ? [["Cancelled", `${dateTime(o.cancelled_at)}: ${o.cancel_reason}`]] as [string, string][] : []),
                ]} />
                <div className="flex flex-wrap items-center gap-2">
                  <Button onClick={() => downloadJson(`${o.order_id}.json`, o)}>Export JSON</Button>
                  {o.status === "CONFIRMED" && (
                    <>
                      <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason for cancelling"
                        className="rounded-md border border-slate-300 px-2 py-1.5 text-sm" aria-label="Cancel reason" />
                      <Button variant="danger" disabled={!reason.trim() || cancel.isPending} onClick={() => cancel.mutate()}>Cancel order</Button>
                    </>
                  )}
                </div>
                {cancel.isError && <ErrorBox error={cancel.error} />}
              </div>
            </div>
          </td>
        </tr>
      )}
    </>
  );
}
