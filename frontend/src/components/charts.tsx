/** Charts follow one visual system: series-1 blue for single-series bars, thin marks with 4px rounded data ends,
 * recessive grid and axes, a hover tooltip on every mark, and a table view for exact numbers. Text never takes the
 * series colour. The one multi-series chart uses the validated categorical slots 1-3 with a legend. */
import { useState, type ReactNode } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Button, Table, Td } from "./ui";

const SERIES = ["#257de0", "#f47230", "#00b894"]; // reference palette slots 1-3 (validated, light mode)
const AXIS = { fontSize: 12, fill: "#475569" };
const GRID = "#e2e8f0";

export interface Datum { label: string; value: number }

function TipBox({ active, payload, label, format }: { active?: boolean;
  payload?: { name?: string; value?: number; color?: string }[]; label?: string; format: (v: number) => string }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-md border border-slate-200 bg-white px-3 py-2 text-xs shadow-sm">
      <div className="mb-1 font-medium text-slate-800">{label}</div>
      {payload.map((p, i) => (
        <div key={i} className="flex items-center gap-2 text-slate-700">
          {payload.length > 1 && <span className="inline-block h-2 w-2 rounded-sm" style={{ background: p.color }} />}
          {payload.length > 1 && <span>{p.name}</span>}
          <span className="font-medium tabular-nums">{format(Number(p.value ?? 0))}</span>
        </div>
      ))}
    </div>
  );
}

function WithTable({ chart, table, caption }: { chart: ReactNode; table: ReactNode; caption?: string }) {
  const [showTable, setShowTable] = useState(false);
  return (
    <div>
      <div className="mb-1 flex items-center justify-between">
        <span className="text-xs text-slate-500">{caption}</span>
        <Button variant="ghost" onClick={() => setShowTable((s) => !s)}>{showTable ? "Show chart" : "Show table"}</Button>
      </div>
      {showTable ? table : chart}
    </div>
  );
}

/** Horizontal bars for categories (labels stay readable). */
export function HBarChart({ data, format = (v) => String(v), caption, valueLabel = "Value", money }: { data: Datum[];
  format?: (v: number) => string; caption?: string; valueLabel?: string; money?: boolean }) {
  const height = Math.max(120, data.length * 34 + 40);
  // room for the longest direct label so it is never clipped
  const right = Math.min(130, 16 + Math.max(...data.map((d) => format(d.value).length), 1) * 7.5);
  const chart = (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart data={data} layout="vertical" margin={{ top: 4, right, bottom: 4, left: 8 }} barCategoryGap={8}>
        <CartesianGrid horizontal={false} stroke={GRID} />
        <XAxis type="number" tick={AXIS} axisLine={false} tickLine={false} allowDecimals={false} hide={money}
          tickFormatter={(v: number) => format(v)} />
        <YAxis type="category" dataKey="label" tick={AXIS} axisLine={false} tickLine={false} width={170} />
        <Tooltip cursor={{ fill: "#f1f5f9" }} content={<TipBox format={format} />} />
        <Bar dataKey="value" name={valueLabel} fill={SERIES[0]} radius={[0, 4, 4, 0]} maxBarSize={22}
          label={{ position: "right", fill: "#334155", fontSize: 12, formatter: (v: unknown) => format(Number(v)) }} />
      </BarChart>
    </ResponsiveContainer>
  );
  const table = (
    <Table head={["", valueLabel]} dense>
      {data.map((d) => <tr key={d.label}><Td>{d.label}</Td><Td className="tabular-nums">{format(d.value)}</Td></tr>)}
    </Table>
  );
  return <WithTable chart={chart} table={table} caption={caption} />;
}

/** Up to three series side by side per category, with a legend (identity is never colour alone). */
export function GroupedBarChart({ data, series, caption }: { data: Record<string, string | number>[];
  series: { key: string; label: string }[]; caption?: string }) {
  const chart = (
    <ResponsiveContainer width="100%" height={240}>
      <BarChart data={data} margin={{ top: 8, right: 8, bottom: 4, left: 0 }} barGap={2}>
        <CartesianGrid vertical={false} stroke={GRID} />
        <XAxis dataKey="label" tick={AXIS} axisLine={{ stroke: GRID }} tickLine={false} />
        <YAxis tick={AXIS} axisLine={false} tickLine={false} allowDecimals={false} width={32} />
        <Tooltip cursor={{ fill: "#f1f5f9" }} content={<TipBox format={(v) => String(v)} />} />
        <Legend wrapperStyle={{ fontSize: 12, color: "#334155" }} />
        {series.slice(0, 3).map((s, i) => (
          <Bar key={s.key} dataKey={s.key} name={s.label} fill={SERIES[i]} radius={[4, 4, 0, 0]} maxBarSize={28} />
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
  const table = (
    <Table head={["", ...series.map((s) => s.label)]} dense>
      {data.map((d) => (
        <tr key={String(d.label)}>
          <Td>{d.label}</Td>
          {series.map((s) => <Td key={s.key} className="tabular-nums">{d[s.key]}</Td>)}
        </tr>
      ))}
    </Table>
  );
  return <WithTable chart={chart} table={table} caption={caption} />;
}
