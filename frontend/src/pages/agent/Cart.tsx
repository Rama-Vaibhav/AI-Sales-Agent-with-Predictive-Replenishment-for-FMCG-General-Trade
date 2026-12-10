/** Panel 4: the cart (latest order draft) and the confirmed order, as a table and as the JSON the server holds. */
import type { CallView } from "../../api/types";
import { inr } from "../../lib/format";
import { cartJson } from "./helpers";

export function CartTotal({ call }: { call: CallView | null }) {
  const draft = call?.drafts.length ? call.drafts[call.drafts.length - 1] : null;
  return <span className="font-mono text-sm font-semibold">{inr(draft?.total_inr ?? 0)}</span>;
}

export function Cart({ call, simulatedTime }: { call: CallView | null; simulatedTime: string | null }) {
  if (!call) return <p className="p-4 text-sm text-slate-500">The order builds up here line by line.</p>;
  const draft = call.drafts.length ? call.drafts[call.drafts.length - 1] : null;
  return (
    <div className="space-y-2 p-3">
      {draft && draft.lines.length > 0 ? (
        <table className="w-full text-xs">
          <thead className="text-left text-slate-500">
            <tr><th className="py-1">Product</th><th className="text-right">Qty</th><th className="text-right">Price</th><th className="text-right">Total</th></tr>
          </thead>
          <tbody>
            {draft.lines.map((l) => (
              <tr key={l.sku_id} className="border-t border-slate-100">
                <td className="py-1">{l.product}<div className="text-[11px] text-slate-500">said: “{l.original_expression}”</div></td>
                <td className="text-right tabular-nums">{l.quantity_units}</td>
                <td className="text-right tabular-nums">{inr(l.unit_price_inr)}</td>
                <td className="text-right tabular-nums">{inr(l.line_total_inr)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : <p className="text-xs text-slate-500">No order lines yet.</p>}
      <p className="text-[11px] text-slate-500">Billing prices only. An order is placed only after the full read-back and a clear yes.</p>
      <pre className="max-h-[60vh] overflow-auto rounded-md border border-slate-200 bg-slate-50 p-2 text-[11px] leading-snug">
        {JSON.stringify(cartJson(call, simulatedTime), null, 2)}
      </pre>
    </div>
  );
}
