/** The cart (latest order draft) and the confirmed order, as line items and as the JSON the server holds. */
import type { CallView } from "../../api/types";
import { IconBraces, IconCart, IconCheck } from "../../components/icons";
import { cx } from "../../components/ui";
import { inr } from "../../lib/format";
import { cartJson } from "./helpers";
import { JsonBlock } from "./JsonBlock";

export function CartTotal({ call }: { call: CallView | null }) {
  const draft = call?.drafts.length ? call.drafts[call.drafts.length - 1] : null;
  return <span className="font-mono text-sm font-semibold tabular-nums text-slate-900">{inr(draft?.total_inr ?? 0)}</span>;
}

export function Cart({ call, simulatedTime }: { call: CallView | null; simulatedTime: string | null }) {
  if (!call) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-3 px-8 py-10 text-center">
        <span aria-hidden className="grid size-11 place-items-center rounded-2xl bg-slate-50 text-slate-400 ring-1 ring-slate-200"><IconCart size={18} /></span>
        <p className="max-w-xs text-sm text-slate-500">The order builds up here line by line.</p>
      </div>
    );
  }
  const draft = call.drafts.length ? call.drafts[call.drafts.length - 1] : null;
  const order = call.orders.length ? call.orders[call.orders.length - 1] : null;
  const lines = draft?.lines ?? [];
  const units = lines.reduce((a, l) => a + l.quantity_units, 0);
  const status = order ? null : !draft ? null : draft.status === "ABANDONED"
    ? { tone: "bad", text: `Draft v${draft.version} abandoned` }
    : draft.last_summary_version === draft.version
      ? { tone: "wait", text: `Read back v${draft.version}: waiting for the retailer's yes` }
      : { tone: "draft", text: `Draft v${draft.version}: not read back yet` };
  return (
    <div className="space-y-3 p-4">
      {order && (
        <div className="flex animate-fade-up gap-3 rounded-xl bg-emerald-50/80 p-3 ring-1 ring-inset ring-emerald-200">
          <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-full bg-emerald-500 text-white shadow-sm shadow-emerald-500/30">
            <IconCheck size={15} strokeWidth={3} /></span>
          <div className="min-w-0 text-xs">
            <div className="text-[13px] font-semibold text-emerald-800">Order confirmed <span className="font-mono font-medium text-emerald-700">{order.order_id}</span></div>
            {order.confirmation_quote && <p className="mt-0.5 italic text-slate-600">“{order.confirmation_quote}”</p>}
            <p className="mt-0.5 text-slate-500">confirms draft v{order.draft_version}</p>
          </div>
        </div>
      )}
      {status && (
        <div className={cx("rounded-xl px-3 py-2 text-xs font-medium ring-1 ring-inset", status.tone === "bad"
          ? "bg-red-50 text-red-800 ring-red-200" : status.tone === "wait" ? "bg-amber-50 text-amber-900 ring-amber-200"
            : "bg-slate-50 text-slate-600 ring-slate-200")}>{status.text}</div>
      )}
      {lines.length > 0 ? (
        <div className="rounded-xl ring-1 ring-inset ring-slate-200/80">
          <ul className="divide-y divide-slate-100">
            {lines.map((l) => (
              <li key={l.sku_id} className="flex animate-fade-up items-start justify-between gap-3 px-3 py-2.5">
                <div className="min-w-0">
                  <div className="text-[13px] font-medium text-slate-800">{l.product}</div>
                  {l.original_expression && <div className="mt-0.5 truncate text-[11px] text-slate-500">said: “{l.original_expression}”</div>}
                </div>
                <div className="shrink-0 text-right tabular-nums">
                  <div className="text-[13px] font-semibold text-slate-900">{inr(l.line_total_inr)}</div>
                  <div className="text-[11px] text-slate-500">{l.quantity_units} × {inr(l.unit_price_inr)}</div>
                </div>
              </li>
            ))}
          </ul>
          <div className="flex items-center justify-between rounded-b-xl bg-slate-50 px-3 py-2 text-xs">
            <span className="text-slate-500">{units} unit{units === 1 ? "" : "s"} · {lines.length} line{lines.length === 1 ? "" : "s"}</span>
            <span className="font-mono text-[13px] font-semibold tabular-nums text-slate-900">{inr(draft?.total_inr ?? 0)}</span>
          </div>
        </div>
      ) : <p className="rounded-xl bg-slate-50 px-3 py-2.5 text-xs text-slate-500 ring-1 ring-inset ring-slate-200/80">No order lines yet.</p>}
      <p className="text-[11px] leading-relaxed text-slate-500">Billing prices only. An order is placed only after the full read-back and a clear yes.</p>
      <section>
        <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
          <IconBraces size={12} /> Order JSON</div>
        <JsonBlock value={cartJson(call, simulatedTime)} className="max-h-[60vh]" />
      </section>
    </div>
  );
}
