/** Every tool the agent called, as a timeline grouped by turn, with its input, its result and any state change. */
import { useState } from "react";
import type { CallView, Message } from "../../api/types";
import { IconAlert, IconArrowRight, IconCheck, IconChevronDown, IconWrench } from "../../components/icons";
import { cx } from "../../components/ui";
import { humanize } from "../../lib/format";
import { toolGroups, toolOk, toolStatus } from "./helpers";
import { JsonBlock } from "./JsonBlock";

export function ToolCallsHeader({ call }: { call: CallView | null }) {
  const tools = call?.messages.filter((m) => m.role === "tool") ?? [];
  const blocked = tools.filter((m) => !toolOk(m)).length;
  return (
    <span className={cx("rounded-full px-2.5 py-0.5 text-[11px] font-medium ring-1 ring-inset", blocked
      ? "bg-amber-50 text-amber-800 ring-amber-200" : "bg-slate-50 text-slate-600 ring-slate-200")}>
      {tools.length} call{tools.length === 1 ? "" : "s"} · {blocked} blocked
    </span>
  );
}

export function ToolCalls({ call }: { call: CallView | null }) {
  if (!call) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-3 px-8 py-10 text-center">
        <span aria-hidden className="grid size-11 place-items-center rounded-2xl bg-slate-50 text-slate-400 ring-1 ring-slate-200"><IconWrench size={18} /></span>
        <p className="max-w-xs text-sm text-slate-500">Tool calls appear here as the agent works.</p>
      </div>
    );
  }
  const groups = toolGroups(call.messages);
  return (
    <ol className="px-4 py-4">
      {groups.map((g, gi) => (
        <li key={g.turn} className="relative pb-3 pl-6 last:pb-0">
          {gi < groups.length - 1 && <span aria-hidden className="absolute bottom-0 left-[5px] top-4 w-px bg-slate-200" />}
          <span aria-hidden className={cx("absolute left-0 top-[5px] size-[11px] rounded-full ring-[3px]", g.tools.length
            ? "bg-accent-500 ring-accent-100" : "bg-slate-300 ring-slate-100")} />
          <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Turn {g.turn} · {g.role}
            {!g.tools.length && <span className="font-normal normal-case tracking-normal text-slate-300"> · no tool calls</span>}
          </div>
          {g.tools.length > 0 && (
            <div className="mt-2 space-y-2">
              {g.tools.map((m, i) => <ToolCard key={m.id} m={m} index={i + 1} />)}
            </div>
          )}
        </li>
      ))}
    </ol>
  );
}

function ToolCard({ m, index }: { m: Message; index: number }) {
  const [open, setOpen] = useState<"input" | "result" | null>(null);
  const ok = toolOk(m);
  const r = (m.tool_result ?? {}) as { message?: string; question?: string };
  const changed = m.state_after && m.state_before !== m.state_after;
  const toggle = (k: "input" | "result") => setOpen((o) => (o === k ? null : k));
  return (
    <div className="animate-fade-up">
      <div className={cx("rounded-xl px-3 py-2.5 ring-1 ring-inset transition-shadow hover:shadow-sm", ok
        ? "bg-white ring-slate-200" : "bg-amber-50/60 ring-amber-300")}>
        <div className="flex items-center gap-2">
          <span aria-hidden className={cx("grid size-5 shrink-0 place-items-center rounded-full", ok
            ? "bg-emerald-50 text-emerald-600 ring-1 ring-emerald-200" : "bg-amber-100 text-amber-700 ring-1 ring-amber-300")}>
            {ok ? <IconCheck size={11} strokeWidth={3} /> : <IconAlert size={11} strokeWidth={2.5} />}
          </span>
          <span className="min-w-0 truncate font-mono text-[13px] font-semibold text-slate-900">{m.tool_name}</span>
          <span className="ml-auto shrink-0 font-mono text-[11px] text-slate-400">#{index}</span>
          <span className={cx("shrink-0 rounded-md px-1.5 py-0.5 font-mono text-[10.5px] font-semibold", ok
            ? "bg-emerald-50 text-emerald-700" : "bg-amber-100 text-amber-900")}>{toolStatus(m)}</span>
        </div>
        {!ok && (r.message || r.question) && <p className="mt-1.5 pl-7 text-xs leading-relaxed text-amber-900">{r.message ?? r.question}</p>}
        <div className="mt-2 flex gap-1 pl-7">
          {(["input", "result"] as const).map((k) => (
            <button key={k} type="button" onClick={() => toggle(k)} aria-expanded={open === k}
              className={cx("inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-medium transition",
                open === k ? "bg-slate-900 text-white" : "bg-slate-50 text-slate-500 ring-1 ring-inset ring-slate-200 hover:text-slate-800")}>
              {k === "input" ? "Input" : "Result"}
              <IconChevronDown size={11} className={cx("transition-transform", open === k && "rotate-180")} />
            </button>
          ))}
        </div>
        {open && <JsonBlock value={(open === "input" ? m.tool_args : m.tool_result) ?? {}} className="mt-2 max-h-64" />}
      </div>
      {changed && (
        <div className="ml-2.5 flex flex-wrap items-center gap-1.5 border-l-2 border-dotted border-slate-200 py-1.5 pl-3 text-[11px] text-slate-500">
          state
          <span className="rounded-md bg-amber-50 px-1.5 py-0.5 font-medium text-amber-800 ring-1 ring-inset ring-amber-200/70">{humanize(m.state_before)}</span>
          <IconArrowRight size={12} className="text-slate-400" />
          <span className="rounded-md bg-emerald-50 px-1.5 py-0.5 font-medium text-emerald-700 ring-1 ring-inset ring-emerald-200/70">{humanize(m.state_after)}</span>
          {typeof m.tools_active_after === "number" && (
            <span className="rounded-md bg-accent-50 px-1.5 py-0.5 font-medium text-accent-700 ring-1 ring-inset ring-accent-100">{m.tools_active_after} tools active</span>
          )}
        </div>
      )}
    </div>
  );
}
