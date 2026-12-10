/** Where the call stands: the privacy gate, identity, order status, tools, language, voice, the state path and the
 * pre-call brief (hidden until the retailer's identity is confirmed). The audit log opens from the panel header. */
import { useQuery } from "@tanstack/react-query";
import { Fragment, useState, type ReactNode } from "react";
import { api } from "../../api/client";
import type { AuditRow, CallView, DashboardRetailer } from "../../api/types";
import { IconArrowRight, IconLock, IconScroll, IconShield, IconUnlock } from "../../components/icons";
import { Badge, cx, Drawer, StatusBadge } from "../../components/ui";
import { humanize, inr, languageName, time } from "../../lib/format";
import { speechCode } from "./helpers";
import { JsonBlock } from "./JsonBlock";

export function SessionState({ call, retailer, voiceOut, ttsOk, engineLabel }: {
  call: CallView | null; retailer: DashboardRetailer | null; voiceOut: boolean; ttsOk: boolean; engineLabel: string }) {
  if (!call) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-2.5 px-6 py-5 text-center">
        <span aria-hidden className="grid size-11 place-items-center rounded-2xl bg-slate-50 text-slate-400 ring-1 ring-slate-200"><IconShield size={18} /></span>
        <p className="max-w-xs text-sm text-slate-500">No call yet. The session state, the privacy gate and the pre-call
          brief appear here once the call starts.</p>
      </div>
    );
  }
  const draft = call.drafts.length ? call.drafts[call.drafts.length - 1] : null;
  const order = call.orders.length ? call.orders[call.orders.length - 1] : null;
  const lastRetailer = [...call.messages].reverse().find((m) => m.role === "retailer");
  const lastAgent = [...call.messages].reverse().find((m) => m.role === "agent");
  const heard = (lastRetailer?.tool_result as { stt_language_code?: string } | null)?.stt_language_code;
  const wrongPerson = call.outcome === "WRONG_PERSON";
  const path = [call.transitions[0]?.from, ...call.transitions.map((t) => t.to)].filter(Boolean) as string[];

  return (
    <div className="space-y-4 p-4 text-sm">
      <div className={cx("flex gap-3 rounded-xl p-3 ring-1 ring-inset transition-colors duration-500", call.verified
        ? "bg-emerald-50/80 ring-emerald-200" : "bg-amber-50/80 ring-amber-200")}>
        <span aria-hidden className={cx("grid size-9 shrink-0 place-items-center rounded-xl text-white shadow-sm",
          call.verified ? "bg-emerald-500 shadow-emerald-500/30" : "bg-amber-400 shadow-amber-400/30")}>
          {call.verified ? <IconUnlock size={17} /> : <IconLock size={17} />}
        </span>
        <div className="min-w-0">
          <div className={cx("text-[13px] font-semibold", call.verified ? "text-emerald-800" : "text-amber-900")}>
            Privacy gate: {call.verified ? "UNLOCKED" : "LOCKED"}</div>
          <p className="mt-0.5 text-xs leading-relaxed text-slate-600">{call.verified
            ? "Identity verified: the brief and the ordering tools are now available."
            : "Identity not confirmed. The agent knows only the store name; purchase history, predictions and ordering tools stay locked."}</p>
        </div>
      </div>

      <Rows rows={[
        ["Retailer", <>{call.retailer_id} · {call.retailer_name}{retailer ? ` · ${retailer.city}` : ""}</>],
        ["Identity", call.verified ? <Badge tone="good">VERIFIED</Badge>
          : wrongPerson ? <Badge tone="critical">WRONG PERSON</Badge> : <Badge tone="warning">NOT VERIFIED</Badge>],
        ["Order", order ? <span className="flex flex-wrap items-center gap-1.5"><Badge tone="good">PLACED</Badge> <span className="font-mono text-xs">{order.order_id}</span></span>
          : draft ? <span className="flex flex-wrap items-center gap-1.5"><Badge tone={draft.status === "ABANDONED" ? "critical" : "warning"}>{draft.status === "ABANDONED" ? "ABANDONED"
            : draft.last_summary_version === draft.version ? "AWAITING YES" : "DRAFT"}</Badge>
            <span className="text-xs text-slate-500">v{draft.version}{draft.last_summary_version ? ` · read back v${draft.last_summary_version}` : ""}</span></span>
          : <span className="text-slate-400">none</span>],
        ["Call status", <span className="flex flex-wrap gap-1"><StatusBadge status={call.state} />
          {call.outcome && <StatusBadge status={call.outcome} />}</span>],
        ["Engine", engineLabel],
        ["Active tools", call.allowed_tools.length ? (
          <details className="group"><summary className="cursor-pointer select-none text-slate-700 marker:text-slate-400">{call.allowed_tools.length} tools</summary>
            <div className="mt-1.5 flex flex-wrap gap-1">{call.allowed_tools.map((t) =>
              <span key={t} className="rounded-md bg-slate-100 px-1.5 py-0.5 font-mono text-[10.5px] text-slate-600">{t}</span>)}</div></details>
        ) : <span className="text-slate-400">0 tools (call ended)</span>],
        ["Language", <>{languageName(call.language_initial)} → {languageName(call.language_current)} <span className="font-mono text-xs text-slate-400">({speechCode(call.language_current)})</span></>],
        ["Heard / spoken", <span className="font-mono text-xs">heard {heard ?? speechCode(lastRetailer?.language)} · spoken {speechCode(lastAgent?.language)}</span>],
        ["Voice", !voiceOut ? <span className="text-slate-400">voice output off (text only)</span>
          : ttsOk ? <Badge tone="good">Sarvam TTS on</Badge>
            : <Badge tone="warning">no voice for {languageName(call.language_current)}: text only</Badge>],
      ]} />

      <section>
        <Heading>State path</Heading>
        <div className="flex flex-wrap items-center gap-1 text-[11px]">
          {path.map((s, i) => (
            <Fragment key={i}>
              {i > 0 && <IconArrowRight size={11} className="text-slate-300" />}
              <span className={cx("rounded-md px-1.5 py-0.5", i === path.length - 1
                ? "bg-gradient-to-r from-accent-600 to-violet-600 font-medium text-white shadow-sm shadow-accent-600/25"
                : "bg-slate-100 text-slate-600")}>{humanize(s)}</span>
            </Fragment>
          ))}
        </div>
      </section>

      <Brief call={call} />
    </div>
  );
}

function Heading({ children }: { children: ReactNode }) {
  return <div className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">{children}</div>;
}

function Rows({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="divide-y divide-slate-100 rounded-xl ring-1 ring-inset ring-slate-200/80">
      {rows.map(([k, v]) => (
        <div key={k} className="grid grid-cols-[6.75rem_minmax(0,1fr)] items-baseline gap-3 px-3 py-2">
          <dt className="text-xs text-slate-500">{k}</dt>
          <dd className="min-w-0 text-[13px] text-slate-800">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function Brief({ call }: { call: CallView }) {
  const ctx = call.context_snapshot;
  if (!call.verified) {
    return (
      <p className="flex items-start gap-2 rounded-xl bg-slate-50 px-3 py-2.5 text-xs text-slate-500 ring-1 ring-inset ring-slate-200/80">
        <IconLock size={13} className="mt-px shrink-0 text-slate-400" />
        <span><b className="font-semibold text-slate-600">Pre-call brief</b> is hidden until the retailer confirms who they are.</span>
      </p>
    );
  }
  const r = ctx.retailer as { segment?: string; outlet_type?: string; calling_window?: string; preferred_brands?: string[] };
  const opps = ctx.replenishment_opportunities as { sku_id: string; product: string; status: string; suggested_qty?: number;
    fulfillable_qty?: number; atp?: number; interval_days?: number; billing_price_inr?: string; confidence?: string }[];
  const cross = ctx.cross_sell_candidate as { product?: string; trial_qty?: number; atp?: number; reason?: string } | null;
  const nba = ctx.nba as { action?: string; why?: string } | null;
  return (
    <section className="animate-fade-up">
      <Heading>Pre-call brief</Heading>
      <Rows rows={[
        ["Outlet", `${r.outlet_type ?? "–"} · ${r.segment ?? "–"} · ${ctx.distributor_id}`],
        ["Preferences", `${r.preferred_brands?.join(", ") || "–"} · window ${r.calling_window ?? "–"}`],
        ["Next action", nba ? `${humanize(nba.action)}` : "–"],
      ]} />
      {nba?.why && <p className="mt-2 text-xs leading-relaxed text-slate-600">{nba.why}</p>}
      {opps.length > 0 && (
        <ul className="mt-2 space-y-1.5">
          {opps.map((o) => (
            <li key={o.sku_id} className="rounded-xl bg-white px-3 py-2 text-xs ring-1 ring-inset ring-slate-200/80">
              <div className="flex items-start justify-between gap-2"><span className="font-medium text-slate-800">{o.product}</span><StatusBadge status={o.status} /></div>
              <div className="mt-0.5 text-slate-500">suggest {o.suggested_qty ?? "–"} · can supply {o.fulfillable_qty ?? "–"} (stock {o.atp ?? "–"})
                {o.interval_days ? ` · every ${o.interval_days} d` : ""}{o.billing_price_inr ? ` · ${inr(o.billing_price_inr)}` : ""}
                {o.confidence ? ` · ${humanize(o.confidence)}` : ""}</div>
            </li>
          ))}
        </ul>
      )}
      {cross?.product && (
        <p className="mt-2 rounded-xl bg-accent-50/60 px-3 py-2 text-xs leading-relaxed text-slate-700 ring-1 ring-inset ring-accent-100">
          <b className="font-semibold text-accent-800">One cross-sell idea:</b> {cross.product} (trial {cross.trial_qty}, stock {cross.atp}). {cross.reason}</p>
      )}
    </section>
  );
}

/** The panel-header button that opens this call's audit log. */
export function AuditLogButton({ callId }: { callId: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}
        className="inline-flex items-center gap-1.5 rounded-lg bg-white px-2.5 py-1 text-xs font-medium text-slate-600 ring-1 ring-inset ring-slate-200 transition hover:bg-slate-50 hover:text-slate-900">
        <IconScroll size={13} /> Audit log</button>
      <AuditDrawer callId={callId} open={open} onClose={() => setOpen(false)} />
    </>
  );
}

function AuditDrawer({ callId, open, onClose }: { callId: string; open: boolean; onClose: () => void }) {
  const q = useQuery({ queryKey: ["audit", callId], enabled: open, queryFn: () => api.get<AuditRow[]>(`/calls/${callId}/audit`) });
  return (
    <Drawer open={open} onClose={onClose} title="Audit log for this call">
      {q.isLoading ? <p className="text-sm text-slate-500">Loading…</p> : (
        <ol className="relative space-y-2 text-xs">
          {(q.data ?? []).map((a) => (
            <li key={a.id} className="rounded-xl px-3 py-2 ring-1 ring-inset ring-slate-200">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                <span className="font-mono text-slate-400">{time(a.at)}</span>
                <b className="font-mono font-semibold text-slate-800">{a.action}</b>
                <span className="rounded bg-slate-100 px-1.5 py-px text-[10.5px] text-slate-500">{a.actor.toLowerCase()}</span>
              </div>
              <details className="mt-1"><summary className="cursor-pointer select-none text-slate-500">details</summary>
                <JsonBlock value={a.payload} className="mt-1.5 max-h-72" /></details>
            </li>
          ))}
        </ol>
      )}
    </Drawer>
  );
}
