/** Panel 2: every tool the agent called, grouped by turn, with its input, its result and any state change. */
import type { CallView, Message } from "../../api/types";
import { cx } from "../../components/ui";
import { humanize } from "../../lib/format";
import { toolGroups, toolOk, toolStatus } from "./helpers";

export function ToolCallsHeader({ call }: { call: CallView | null }) {
  const tools = call?.messages.filter((m) => m.role === "tool") ?? [];
  const blocked = tools.filter((m) => !toolOk(m)).length;
  return (
    <span className={cx("rounded px-2 py-0.5 text-xs", blocked ? "bg-amber-50 text-amber-800" : "bg-slate-100 text-slate-600")}>
      {tools.length} call{tools.length === 1 ? "" : "s"} · {blocked} blocked
    </span>
  );
}

export function ToolCalls({ call }: { call: CallView | null }) {
  if (!call) return <p className="p-4 text-sm text-slate-500">Tool calls appear here as the agent works.</p>;
  return (
    <div className="space-y-1 p-3">
      {toolGroups(call.messages).map((g) => (
        <div key={g.turn}>
          <div className="border-b border-dashed border-slate-200 py-1 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
            Turn {g.turn} · {g.role}
          </div>
          <div className="space-y-2 py-2">
            {g.tools.map((m, i) => <ToolCard key={m.id} m={m} index={i + 1} />)}
          </div>
        </div>
      ))}
    </div>
  );
}

function ToolCard({ m, index }: { m: Message; index: number }) {
  const ok = toolOk(m);
  const r = (m.tool_result ?? {}) as { message?: string; question?: string };
  const changed = m.state_after && m.state_before !== m.state_after;
  return (
    <>
      <div className={cx("rounded-md border bg-white px-3 py-2", ok ? "border-slate-200" : "border-amber-300 bg-amber-50/40")}>
        <div className="flex items-center gap-2">
          <span className="rounded bg-slate-100 px-1.5 text-[11px] text-slate-500">#{index}</span>
          <span className="font-mono text-sm font-semibold text-slate-900">{m.tool_name}</span>
          <span className={cx("rounded px-1.5 py-0.5 font-mono text-[11px] font-semibold",
            ok ? "bg-green-50 text-good-text" : "bg-amber-100 text-amber-900")}>{toolStatus(m)}</span>
        </div>
        <details className="mt-1 text-xs text-slate-600">
          <summary className="cursor-pointer select-none">input</summary>
          <pre className="mt-1 max-h-48 overflow-auto rounded bg-slate-50 p-2 text-[11px]">{JSON.stringify(m.tool_args ?? {}, null, 2)}</pre>
        </details>
        <details className="text-xs text-slate-600">
          <summary className="cursor-pointer select-none">result</summary>
          <pre className="mt-1 max-h-64 overflow-auto rounded bg-slate-50 p-2 text-[11px]">{JSON.stringify(m.tool_result ?? {}, null, 2)}</pre>
        </details>
        {!ok && (r.message || r.question) && <p className="mt-1 text-xs text-amber-900">{r.message ?? r.question}</p>}
      </div>
      {changed && (
        <div className="flex flex-wrap items-center gap-1.5 pl-1 text-[11px] text-slate-500">
          state
          <span className="rounded bg-amber-50 px-1.5 py-0.5 font-medium text-amber-800">{humanize(m.state_before)}</span>→
          <span className="rounded bg-green-50 px-1.5 py-0.5 font-medium text-good-text">{humanize(m.state_after)}</span>
          {typeof m.tools_active_after === "number" && (
            <span className="rounded bg-accent-50 px-1.5 py-0.5 text-accent-800">{m.tools_active_after} tools active</span>
          )}
        </div>
      )}
    </>
  );
}
