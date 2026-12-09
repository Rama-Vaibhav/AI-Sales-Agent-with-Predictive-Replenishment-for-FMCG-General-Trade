import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import type { DistributorRow, Evaluation, Funnel, RecommendationStats } from "../api/types";
import { GroupedBarChart, HBarChart } from "../components/charts";
import { ENGINE_NAMES } from "../components/Layout";
import { Card, KeyValue, PageHeader, QueryView, SourceTag, Table, Td } from "../components/ui";
import { humanize, inr, languageName, num, pct } from "../lib/format";

export function AnalyticsPage() {
  const funnel = useQuery({ queryKey: ["analytics", "funnel"], queryFn: () => api.get<Funnel>("/analytics/funnel") });
  const dist = useQuery({ queryKey: ["analytics", "distributors"],
    queryFn: () => api.get<{ distributors: DistributorRow[]; definitions: Record<string, string> }>("/analytics/distributors") });
  const rec = useQuery({ queryKey: ["analytics", "recommendations"], queryFn: () => api.get<RecommendationStats>("/analytics/recommendations") });
  const evaluation = useQuery({ queryKey: ["evaluation"], queryFn: () => api.get<Evaluation>("/intelligence/evaluation") });

  return (
    <div className="space-y-4">
      <PageHeader title="Analytics" subtitle="All from stored records. Prototype activity starts at zero and grows with each simulated call; nothing here is estimated or hardcoded." />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title={<>Conversion funnel <SourceTag source="prototype activity" /></>}>
          <QueryView q={funnel} isEmpty={(f) => f.stages[0].count === 0} empty="No calls yet.">
            {(f) => <HBarChart data={f.stages.map((s) => ({ label: s.label, value: s.count }))} valueLabel="Calls" />}
          </QueryView>
        </Card>
        <Card title={<>Call outcomes <SourceTag source="prototype activity" /></>}>
          <QueryView q={funnel} isEmpty={(f) => Object.keys(f.outcomes).length === 0} empty="No calls yet.">
            {(f) => (
              <>
                <HBarChart data={Object.entries(f.outcomes).map(([k, v]) => ({ label: humanize(k), value: v }))} valueLabel="Calls" />
                <div className="mt-3 grid grid-cols-2 gap-4 text-xs text-slate-600">
                  <div><span className="font-medium text-slate-700">Opening language: </span>
                    {Object.entries(f.languages).map(([k, v]) => `${languageName(k)} ${v}`).join(" · ")}</div>
                  <div><span className="font-medium text-slate-700">Engine: </span>
                    {Object.entries(f.engines).map(([k, v]) => `${ENGINE_NAMES[k] ?? k} ${v}`).join(" · ")}</div>
                </div>
              </>
            )}
          </QueryView>
        </Card>
      </div>

      <Card title="Distributors: stock, orders and open opportunity">
        <QueryView q={dist}>
          {(d) => (
            <>
              <div className="grid gap-4 lg:grid-cols-2">
                <HBarChart caption="Confirmed order value (prototype activity)" valueLabel="Order value"
                  data={d.distributors.map((x) => ({ label: x.distributor_id, value: Number(x.order_value_inr) }))}
                  format={(v) => inr(v)} money />
                <HBarChart caption="Replenishment value the distributor can fulfil now (computed from workbook data)" valueLabel="Fulfillable value"
                  data={d.distributors.map((x) => ({ label: x.distributor_id, value: Number(x.fulfillable_opportunity_inr) }))}
                  format={(v) => inr(v)} money />
              </div>
              <div className="mt-4">
                <Table head={["Distributor", "Retailers", "SKUs in stock", "Out of stock", "Snapshot units", "Reserved by orders", "Utilisation", "Orders", "Order value"]} dense>
                  {d.distributors.map((x) => (
                    <tr key={x.distributor_id}>
                      <Td className="font-medium">{x.distributor_id}</Td>
                      <Td>{x.retailers}</Td>
                      <Td>{x.skus_in_stock} / {x.skus_stocked}</Td>
                      <Td>{x.skus_out_of_stock}</Td>
                      <Td className="tabular-nums">{num(x.snapshot_units)}</Td>
                      <Td className="tabular-nums">{num(x.reserved_units)}</Td>
                      <Td className="tabular-nums">{pct(x.utilisation, 1)}</Td>
                      <Td>{x.confirmed_orders}</Td>
                      <Td className="tabular-nums">{inr(x.order_value_inr)}</Td>
                    </tr>
                  ))}
                </Table>
                <ul className="mt-2 space-y-0.5 text-xs text-slate-500">
                  {Object.entries(d.definitions).map(([k, v]) => <li key={k}><span className="font-medium">{humanize(k)}:</span> {v}</li>)}
                </ul>
              </div>
            </>
          )}
        </QueryView>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card title={<>How suggestions were received <SourceTag source="prototype activity" /></>}>
          <QueryView q={rec} isEmpty={(r) => r.feedback.length === 0} empty="No reactions recorded yet.">
            {(r) => (
              <>
                <GroupedBarChart
                  data={r.feedback.map((f) => ({ label: humanize(f.kind), ACCEPTED: f.ACCEPTED, DECLINED: f.DECLINED, DEFERRED: f.DEFERRED }))}
                  series={[{ key: "ACCEPTED", label: "Accepted" }, { key: "DECLINED", label: "Declined" }, { key: "DEFERRED", label: "Deferred" }]} />
                <Table head={["Suggestion", "Accepted", "Declined", "Deferred", "Acceptance rate"]} dense>
                  {r.feedback.map((f) => (
                    <tr key={f.kind}><Td>{humanize(f.kind)}</Td><Td>{f.ACCEPTED}</Td><Td>{f.DECLINED}</Td><Td>{f.DEFERRED}</Td><Td>{pct(f.acceptance_rate)}</Td></tr>
                  ))}
                </Table>
                <p className="mt-2 text-xs text-slate-500">{r.definitions.acceptance_rate} {r.definitions.DEFERRED}</p>
              </>
            )}
          </QueryView>
        </Card>
        <Card title={<>Where confirmed order lines came from <SourceTag source="prototype activity" /></>}>
          <QueryView q={rec} isEmpty={(r) => r.order_lines_by_source.length === 0} empty="No confirmed orders yet.">
            {(r) => (
              <Table head={["Source", "Lines", "Units", "Value"]} dense>
                {r.order_lines_by_source.map((s) => (
                  <tr key={s.source}><Td>{humanize(s.source)}</Td><Td>{s.lines}</Td><Td>{num(s.units)}</Td><Td className="tabular-nums">{inr(s.value_inr)}</Td></tr>
                ))}
              </Table>
            )}
          </QueryView>
        </Card>
      </div>

      <Card title="Prediction evaluation">
        <QueryView q={evaluation}>
          {(e) => <EvaluationView e={e} />}
        </QueryView>
      </Card>
    </div>
  );
}

function EvaluationView({ e }: { e: Evaluation }) {
  const qb = e.quantity_backtest as Record<string, Record<string, unknown> | number | string> | null;
  const tb = e.timing_backtest as Record<string, unknown> | null;
  const methods = qb ? Object.entries(qb).filter(([, v]) => typeof v === "object" && v !== null) as [string, Record<string, unknown>][] : [];
  return (
    <div className="space-y-4 text-sm">
      {qb && (
        <div>
          <h3 className="mb-1 font-medium">Quantity backtest <span className="text-xs font-normal text-slate-500">({String(qb.n)} pairs; target: {String(qb.target)})</span></h3>
          <Table head={["Method", "MAE (units)", "MAPE", "Note"]} dense>
            {methods.map(([k, v]) => (
              <tr key={k}>
                <Td>{String(v.description ?? humanize(k))}</Td>
                <Td className="tabular-nums">{String(v.mae_units ?? "—")}</Td>
                <Td className="tabular-nums">{v.mape_pct !== undefined ? `${v.mape_pct}%` : "—"}</Td>
                <Td className="text-xs text-slate-600">{String(v.caveat ?? "")}</Td>
              </tr>
            ))}
          </Table>
        </div>
      )}
      {tb && (
        <div>
          <h3 className="mb-1 font-medium">Reorder-timing backtest</h3>
          <KeyValue items={[
            ["Pairs considered", String(tb.pairs_considered)],
            ["Pairs with enough dated orders", String(tb.eligible_pairs)],
            ["Mean absolute error", tb.mae_days === null ? "not computable" : `${tb.mae_days} days`],
            ["Within 3 days", tb.within_3_days_pct === null ? "not computable" : `${tb.within_3_days_pct}%`],
          ]} />
          {typeof tb.note === "string" && <p className="mt-2 text-xs text-slate-600">{tb.note}</p>}
        </div>
      )}
      {e.outcome_checks && e.outcome_checks.count > 0 && (
        <div>
          <h3 className="mb-1 font-medium">{e.outcome_checks.label}</h3>
          <p className="text-xs text-slate-600">{e.outcome_checks.count} prototype orders compared with the prediction made before them.</p>
        </div>
      )}
    </div>
  );
}
