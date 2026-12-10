import { useQuery } from "@tanstack/react-query";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { api } from "../api/client";
import type { Health } from "../api/types";
import { dateTime } from "../lib/format";
import { ErrorBoundary } from "./ErrorBoundary";
import { Badge, cx, DataNote } from "./ui";

const NAV = [
  { to: "/", label: "← Live agent dashboard", end: true },
  { to: "/overview", label: "Overview" },
  { to: "/replenishment", label: "Replenishment intelligence" },
  { to: "/queue", label: "Today's call queue" },
  { to: "/retailers", label: "Retailer 360" },
  { to: "/calls", label: "Live call" },
  { to: "/orders", label: "Orders" },
  { to: "/exceptions", label: "Exceptions" },
  { to: "/analytics", label: "Analytics" },
  { to: "/settings", label: "Data quality & settings" },
];

export const ENGINE_NAMES: Record<string, string> = { gemini: "Gemini", anthropic: "Claude", rule_based: "Rule-based" };

export function ModeBadge({ engine }: { engine: string | undefined }) {
  if (!engine) return null;
  if (engine === "rule_based") {
    return <Badge tone="warning" title="No AI key: the deterministic engine runs the conversation (English/Hinglish, fixed wording)">RULE-BASED MODE</Badge>;
  }
  const name = ENGINE_NAMES[engine] ?? engine;
  return <Badge tone="accent" title={`${name} runs the conversation`}>AI MODE ({name})</Badge>;
}

export function Layout() {
  const health = useQuery({ queryKey: ["health"], queryFn: () => api.get<Health>("/health"), refetchInterval: 60_000 });
  const h = health.data;
  const location = useLocation();
  return (
    <div className="flex h-full">
      <aside className="flex w-60 shrink-0 flex-col border-r border-slate-200 bg-white">
        <div className="border-b border-slate-200 px-4 py-4">
          <div className="text-sm font-semibold text-slate-900">Intelligent Sales Agent</div>
          <div className="text-xs text-slate-500">Predictive replenishment · prototype</div>
        </div>
        <nav className="flex-1 overflow-y-auto p-2">
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.end}
              className={({ isActive }) => cx("block rounded-md px-3 py-2 text-sm",
                isActive ? "bg-accent-50 font-medium text-accent-800" : "text-slate-600 hover:bg-slate-50 hover:text-slate-900")}>
              {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="border-t border-slate-200 p-3 text-xs text-slate-500">
          Calls are simulated. No telephony.
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <DataNote />
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-white px-6 py-2.5 text-sm">
          <div className="text-slate-600">
            {h ? (
              <>Business time <span className="font-medium text-slate-900">{dateTime(h.clock.now)}</span>
                <span className="ml-2 text-xs text-slate-500">({h.clock.mode} clock)</span></>
            ) : health.isError ? <span className="text-red-700">API not reachable: start the backend on port 8000</span> : "…"}
          </div>
          {h && (
            <div className="flex items-center gap-2">
              <ModeBadge engine={h.providers.llm.effective} />
              <Badge tone="neutral" title={h.providers.voice.fallback_reason ?? undefined}>
                Voice: {h.providers.voice.effective}
              </Badge>
            </div>
          )}
        </header>
        <main className="min-w-0 flex-1 overflow-y-auto px-6 py-5">
          {h?.startup_ingestion_error && (
            <div className="mb-4 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
              Workbook ingestion failed at startup: {h.startup_ingestion_error}
            </div>
          )}
          <ErrorBoundary resetKey={location.pathname}><Outlet /></ErrorBoundary>
        </main>
      </div>
    </div>
  );
}
