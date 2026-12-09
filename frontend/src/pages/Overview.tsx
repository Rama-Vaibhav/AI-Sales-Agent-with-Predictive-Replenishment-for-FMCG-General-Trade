import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { Funnel, NbaSummary, Overview as OverviewT, Tile } from "../api/types";
import { HBarChart } from "../components/charts";
import { Card, PageHeader, QueryView, StatTile } from "../components/ui";
import { dateTime, inr, num, pct } from "../lib/format";

export function tileValue(t: Tile): string {
  if (t.value === null) return "—";
  if (t.unit === "INR") return inr(t.value);
  if (t.unit === "ratio") return pct(Number(t.value), 1);
  return typeof t.value === "number" ? num(t.value) : String(t.value);
}

const GROUPS: { source: string; title: string }[] = [
  { source: "workbook data", title: "From the workbook" },
  { source: "computed from workbook data", title: "Computed by the intelligence engines" },
  { source: "prototype activity", title: "Prototype activity (simulated calls)" },
];

const SECTION_LABELS: Record<string, string> = {
  call_now: "Call now", callbacks: "Callbacks", scheduled: "Scheduled", constrained: "Inventory-constrained",
  service: "Complaints / escalations", skipped: "Skipped", no_action: "No action",
};

export function OverviewPage() {
  const overview = useQuery({ queryKey: ["analytics", "overview"], queryFn: () => api.get<OverviewT>("/analytics/overview") });
  const funnel = useQuery({ queryKey: ["analytics", "funnel"], queryFn: () => api.get<Funnel>("/analytics/funnel") });
  const queue = useQuery({ queryKey: ["nba", "summary"], queryFn: () => api.get<NbaSummary>("/intelligence/next-best-actions/summary") });

  return (
    <div>
      <PageHeader title="Overview"
        subtitle="Every figure is computed from stored records when the page loads. Each tile says whether it comes from the workbook, from the intelligence engines, or from simulated calls in this prototype." />
      <QueryView q={overview}>
        {(o) => (
          <div className="space-y-5">
            {GROUPS.map((g) => {
              const tiles = o.tiles.filter((t) => t.source === g.source);
              return (
                <div key={g.source}>
                  <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">{g.title}</h2>
                  <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
                    {tiles.map((t) => (
                      <StatTile key={t.key} label={t.label} value={tileValue(t)} hint={t.definition}
                        tone={t.key === "dnc_retailers" && Number(t.value) > 0 ? "critical"
                          : t.key === "orders" && Number(t.value) > 0 ? "good" : undefined} />
                    ))}
                  </div>
                </div>
              );
            })}
            <p className="text-xs text-slate-500">As of {dateTime(o.business_now)} business time. Hover a tile for its definition.</p>
          </div>
        )}
      </QueryView>
      <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <Card title="Call funnel (simulated calls)">
          <QueryView q={funnel} isEmpty={(f) => f.stages[0].count === 0}
            empty={<>No calls yet. Start one from <Link className="text-accent-700 underline" to="/queue">today's call queue</Link>.</>}>
            {(f) => <HBarChart data={f.stages.map((s) => ({ label: s.label, value: s.count }))} valueLabel="Calls" />}
          </QueryView>
        </Card>
        <Card title="Today's call queue" actions={<Link to="/queue" className="text-sm text-accent-700 hover:underline">Open queue</Link>}>
          <QueryView q={queue}>
            {(q) => (
              <div>
                <HBarChart data={Object.entries(q.sections).map(([k, v]) => ({ label: SECTION_LABELS[k] ?? k, value: v }))}
                  valueLabel="Retailers" />
                <p className="mt-2 text-xs text-slate-500">{q.note}</p>
              </div>
            )}
          </QueryView>
        </Card>
      </div>
    </div>
  );
}
