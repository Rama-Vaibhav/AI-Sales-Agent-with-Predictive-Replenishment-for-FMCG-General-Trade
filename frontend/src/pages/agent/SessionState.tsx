/** Panel 3: where the call stands. Identity, the privacy gate, order status, tools, language, voice, the state path
 * and the pre-call brief (hidden until the retailer's identity is confirmed). */
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../../api/client";
import type { AuditRow, CallView, DashboardRetailer } from "../../api/types";
import { Badge, cx, Drawer, StatusBadge } from "../../components/ui";
import { humanize, inr, languageName, time } from "../../lib/format";
import { speechCode } from "./helpers";

export function SessionState({ call, retailer, voiceOut, ttsOk, engineLabel }: {
  call: CallView | null; retailer: DashboardRetailer | null; voiceOut: boolean; ttsOk: boolean; engineLabel: string }) {
  const [audit, setAudit] = useState(false);
  if (!call) {
    return <p className="p-4 text-sm text-slate-500">No call yet. The session state, the privacy gate and the pre-call
      brief appear here once the call starts.</p>;
  }
  const draft = call.drafts.length ? call.drafts[call.drafts.length - 1] : null;
  const order = call.orders.length ? call.orders[call.orders.length - 1] : null;
  const lastRetailer = [...call.messages].reverse().find((m) => m.role === "retailer");
  const lastAgent = [...call.messages].reverse().find((m) => m.role === "agent");
  const heard = (lastRetailer?.tool_result as { stt_language_code?: string } | null)?.stt_language_code;
  const wrongPerson = call.outcome === "WRONG_PERSON";
  const path = [call.transitions[0]?.from, ...call.transitions.map((t) => t.to)].filter(Boolean) as string[];

  return (
    <div className="space-y-3 p-3 text-sm">
      <div className="flex justify-end">
        <button type="button" onClick={() => setAudit(true)}
          className="rounded border border-slate-300 bg-white px-2 py-0.5 text-xs text-slate-700 hover:bg-slate-50">Audit log</button>
      </div>
      <Rows rows={[
        ["Retailer", <>{call.retailer_id} · {call.retailer_name}{retailer ? ` · ${retailer.city}` : ""}</>],
        ["Identity", call.verified ? <Badge tone="good">VERIFIED</Badge>
          : wrongPerson ? <Badge tone="critical">WRONG PERSON</Badge> : <Badge tone="warning">NOT VERIFIED</Badge>],
        ["Order", order ? <><Badge tone="good">PLACED</Badge> <span className="font-mono text-xs">{order.order_id}</span></>
          : draft ? <><Badge tone={draft.status === "ABANDONED" ? "critical" : "warning"}>{draft.status === "ABANDONED" ? "ABANDONED"
            : draft.last_summary_version === draft.version ? "AWAITING YES" : "DRAFT"}</Badge>
            <span className="text-xs text-slate-500"> v{draft.version}{draft.last_summary_version ? ` · read back v${draft.last_summary_version}` : ""}</span></>
          : <span className="text-slate-500">none</span>],
        ["Call status", <span className="flex flex-wrap gap-1"><StatusBadge status={call.state} />
          {call.outcome && <StatusBadge status={call.outcome} />}</span>],
        ["Engine", engineLabel],
        ["Active tools", call.allowed_tools.length ? (
          <details><summary className="cursor-pointer">{call.allowed_tools.length} tools</summary>
            <div className="mt-1 flex flex-wrap gap-1">{call.allowed_tools.map((t) =>
              <span key={t} className="rounded bg-slate-100 px-1 font-mono text-[11px]">{t}</span>)}</div></details>
        ) : <span className="text-slate-500">0 tools (call ended)</span>],
        ["Language", <>{languageName(call.language_initial)} → {languageName(call.language_current)} <span className="font-mono text-xs text-slate-500">({speechCode(call.language_current)})</span></>],
        ["Heard / spoken", <span className="font-mono text-xs">heard {heard ?? speechCode(lastRetailer?.language)} · spoken {speechCode(lastAgent?.language)}</span>],
        ["Voice", !voiceOut ? <span className="text-slate-500">voice output off (text only)</span>
          : ttsOk ? <Badge tone="good">Sarvam TTS on</Badge>
            : <Badge tone="warning">no voice for {languageName(call.language_current)}: text only</Badge>],
      ]} />

      <div className={cx("rounded-md border px-3 py-2", call.verified ? "border-green-200 bg-green-50" : "border-amber-200 bg-amber-50")}>
        <div className={cx("font-semibold", call.verified ? "text-good-text" : "text-amber-900")}>
          {call.verified ? "🔓 Privacy gate: UNLOCKED" : "🔒 Privacy gate: LOCKED"}</div>
        <p className="text-xs text-slate-700">{call.verified
          ? "Identity verified: the brief and the ordering tools are now available."
          : "Identity not confirmed. The agent knows only the store name; purchase history, predictions and ordering tools stay locked."}</p>
      </div>

      <div>
        <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">State path</div>
        <div className="flex flex-wrap items-center gap-1 text-[11px]">
          {path.map((s, i) => (
            <span key={i} className="flex items-center gap-1">
              {i > 0 && <span className="text-slate-400">→</span>}
              <span className={cx("rounded px-1.5 py-0.5", i === path.length - 1 ? "bg-accent-600 text-white" : "bg-slate-100 text-slate-600")}>{humanize(s)}</span>
            </span>
          ))}
        </div>
      </div>

      <Brief call={call} />
      <AuditDrawer callId={call.call_id} open={audit} onClose={() => setAudit(false)} />
    </div>
  );
}

function Rows({ rows }: { rows: [string, React.ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[7.5rem_1fr] gap-x-3 gap-y-1.5">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-slate-500">{k}</dt>
          <dd className="min-w-0">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function Brief({ call }: { call: CallView }) {
  const ctx = call.context_snapshot;
  if (!call.verified) {
    return <p className="text-xs text-slate-500"><b>Pre-call brief</b> is hidden until the retailer confirms who they are.</p>;
  }
  const r = ctx.retailer as { segment?: string; outlet_type?: string; calling_window?: string; preferred_brands?: string[] };
  const opps = ctx.replenishment_opportunities as { sku_id: string; product: string; status: string; suggested_qty?: number;
    fulfillable_qty?: number; atp?: number; interval_days?: number; billing_price_inr?: string; confidence?: string }[];
  const cross = ctx.cross_sell_candidate as { product?: string; trial_qty?: number; atp?: number; reason?: string } | null;
  const nba = ctx.nba as { action?: string; why?: string } | null;
  return (
    <div>
      <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">Pre-call brief</div>
      <Rows rows={[
        ["Outlet", `${r.outlet_type ?? "–"} · ${r.segment ?? "–"} · ${ctx.distributor_id}`],
        ["Preferences", `${r.preferred_brands?.join(", ") || "–"} · window ${r.calling_window ?? "–"}`],
        ["Next action", nba ? `${humanize(nba.action)}` : "–"],
      ]} />
      {nba?.why && <p className="mt-1 text-xs text-slate-600">{nba.why}</p>}
      {opps.length > 0 && (
        <ul className="mt-2 space-y-1">
          {opps.map((o) => (
            <li key={o.sku_id} className="rounded border border-slate-100 bg-white px-2 py-1 text-xs">
              <div className="flex justify-between gap-2"><span className="font-medium">{o.product}</span><StatusBadge status={o.status} /></div>
              <div className="text-slate-600">suggest {o.suggested_qty ?? "–"} · can supply {o.fulfillable_qty ?? "–"} (stock {o.atp ?? "–"})
                {o.interval_days ? ` · every ${o.interval_days} d` : ""}{o.billing_price_inr ? ` · ${inr(o.billing_price_inr)}` : ""}
                {o.confidence ? ` · ${humanize(o.confidence)}` : ""}</div>
            </li>
          ))}
        </ul>
      )}
      {cross?.product && <p className="mt-2 text-xs"><b>One cross-sell idea:</b> {cross.product} (trial {cross.trial_qty}, stock {cross.atp}). {cross.reason}</p>}
    </div>
  );
}

function AuditDrawer({ callId, open, onClose }: { callId: string; open: boolean; onClose: () => void }) {
  const q = useQuery({ queryKey: ["audit", callId], enabled: open, queryFn: () => api.get<AuditRow[]>(`/calls/${callId}/audit`) });
  return (
    <Drawer open={open} onClose={onClose} title="Audit log for this call">
      {q.isLoading ? <p className="text-sm text-slate-500">Loading…</p> : (
        <ol className="space-y-1 text-xs">
          {(q.data ?? []).map((a) => (
            <li key={a.id} className="rounded border border-slate-100 px-2 py-1">
              <span className="font-mono text-slate-500">{time(a.at)}</span> · <b>{a.action}</b> · {a.actor.toLowerCase()}
              <details><summary className="cursor-pointer text-slate-500">details</summary>
                <pre className="overflow-auto bg-slate-50 p-1">{JSON.stringify(a.payload, null, 2)}</pre></details>
            </li>
          ))}
        </ol>
      )}
    </Drawer>
  );
}
