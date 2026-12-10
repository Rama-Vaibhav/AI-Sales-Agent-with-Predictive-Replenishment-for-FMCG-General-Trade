import type { UseQueryResult } from "@tanstack/react-query";
import { useEffect, type ReactNode } from "react";
import { ApiError } from "../api/client";
import { humanize } from "../lib/format";
import { IconAlert, IconX } from "./icons";

export function cx(...c: (string | false | null | undefined)[]): string {
  return c.filter(Boolean).join(" ");
}

// ------------------------------------------------------------------ layout
export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold text-slate-900">{title}</h1>
        {subtitle && <p className="mt-1 max-w-3xl text-sm text-slate-600">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Card({ title, actions, children, className }: { title?: ReactNode; actions?: ReactNode;
  children: ReactNode; className?: string }) {
  return (
    <section className={cx("rounded-xl border border-slate-200/80 bg-white shadow-[0_1px_2px_rgb(15_23_42/0.04)]", className)}>
      {(title || actions) && (
        <header className="flex items-center justify-between gap-2 border-b border-slate-100 px-4 py-2.5">
          <h2 className="text-sm font-semibold tracking-tight text-slate-800">{title}</h2>
          {actions}
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

export function SourceTag({ source }: { source: string }) {
  const style = source === "prototype activity" ? "bg-accent-50 text-accent-800"
    : source === "workbook data" ? "bg-slate-100 text-slate-700" : "bg-slate-100 text-slate-600";
  return <span className={cx("rounded px-1.5 py-0.5 text-[11px] font-medium", style)}>{source}</span>;
}

export function StatTile({ label, value, hint, source, tone }: { label: string; value: ReactNode; hint?: string;
  source?: string; tone?: "warning" | "critical" | "good" }) {
  const bar = tone === "warning" ? "border-l-warning" : tone === "critical" ? "border-l-critical"
    : tone === "good" ? "border-l-good" : "border-l-slate-200";
  return (
    <div className={cx("rounded-xl border border-slate-200/80 border-l-4 bg-white px-4 py-3 shadow-[0_1px_2px_rgb(15_23_42/0.04)]", bar)} title={hint}>
      <div className="text-xs font-medium text-slate-500">{label}</div>
      <div className={cx("mt-1 font-semibold tabular-nums text-slate-900 break-words",
        typeof value === "string" && value.length > 10 ? "text-lg" : "text-2xl")}>{value}</div>
      {source && <div className="mt-1.5"><SourceTag source={source} /></div>}
    </div>
  );
}

// ------------------------------------------------------------------ badges
export type Tone = "neutral" | "accent" | "warning" | "critical" | "good" | "muted";

const TONES: Record<Tone, string> = {
  neutral: "bg-slate-100 text-slate-700 ring-slate-200",
  muted: "bg-white text-slate-500 ring-slate-200",
  accent: "bg-accent-50 text-accent-800 ring-accent-100",
  warning: "bg-amber-50 text-amber-800 ring-amber-200",
  critical: "bg-red-50 text-red-700 ring-red-200",
  good: "bg-green-50 text-good-text ring-green-200",
};
const ICON: Partial<Record<Tone, string>> = { warning: "▲", critical: "■", good: "✓" };

export function Badge({ tone = "neutral", children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return (
    <span title={title} className={cx("inline-flex items-center gap-1 whitespace-nowrap rounded-md px-1.5 py-0.5 text-[11px] font-semibold tracking-wide ring-1 ring-inset", TONES[tone])}>
      {ICON[tone] && <span aria-hidden className="text-[9px]">{ICON[tone]}</span>}
      {children}
    </span>
  );
}

/** Status colours are reserved for meaning: amber = overdue / constrained, red = out of stock / DNC,
 * green = confirmed. Everything else is neutral. */
export function statusTone(status: string | null | undefined): Tone {
  switch (status) {
    case "OVERDUE": case "INVENTORY_CONSTRAINED": case "Low stock": case "STALE": case "WARNING":
    case "PENDING": case "OPEN": case "AWAITING_CONFIRMATION":
      return "warning";
    case "Out of stock": case "DNC": case "CALL_FAILED": case "ERROR": case "CANCELLED": case "DNC_REQUESTED":
      return "critical";
    case "CONFIRMED": case "ORDER_CONFIRMED": case "ORDER_PLACED": case "DONE": case "RESOLVED": case "SUCCESS":
      return "good";
    case "DUE_FOR_REORDER": case "APPROACHING_REORDER": case "CALL_NOW":
      return "accent";
    default:
      return "neutral";
  }
}

export function StatusBadge({ status, label }: { status: string | null | undefined; label?: string }) {
  if (!status) return <span className="text-slate-400">—</span>;
  return <Badge tone={statusTone(status)}>{label ?? humanize(status)}</Badge>;
}

// ------------------------------------------------------------------ buttons & inputs
export function Button({ children, onClick, variant = "secondary", disabled, type = "button", title, className }: {
  children: ReactNode; onClick?: () => void; variant?: "primary" | "secondary" | "danger" | "ghost";
  disabled?: boolean; type?: "button" | "submit"; title?: string; className?: string }) {
  const v = {
    primary: "bg-accent-600 text-white shadow-sm shadow-accent-600/20 hover:bg-accent-700 disabled:bg-slate-300 disabled:shadow-none",
    secondary: "bg-white text-slate-700 shadow-sm ring-1 ring-inset ring-slate-300 hover:bg-slate-50 disabled:text-slate-400",
    danger: "bg-white text-red-700 shadow-sm ring-1 ring-inset ring-red-300 hover:bg-red-50 disabled:text-slate-400",
    ghost: "text-slate-600 hover:bg-slate-100 disabled:text-slate-300",
  }[variant];
  return (
    <button type={type} title={title} disabled={disabled} onClick={onClick}
      className={cx("inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium transition-colors",
        "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-500 disabled:cursor-not-allowed", v, className)}>
      {children}
    </button>
  );
}

export function Select({ value, onChange, options, label, allLabel = "All" }: { value: string;
  onChange: (v: string) => void; options: (string | { value: string; label: string })[]; label: string;
  allLabel?: string | null }) {
  return (
    <label className="flex flex-col gap-0.5 text-xs text-slate-500">
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value)}
        className="rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm text-slate-800">
        {allLabel !== null && <option value="">{allLabel}</option>}
        {options.map((o) => typeof o === "string"
          ? <option key={o} value={o}>{humanize(o)}</option>
          : <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </label>
  );
}

export function TextInput({ value, onChange, label, placeholder, type = "text" }: { value: string;
  onChange: (v: string) => void; label: string; placeholder?: string; type?: string }) {
  return (
    <label className="flex flex-col gap-0.5 text-xs text-slate-500">
      {label}
      <input type={type} value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)}
        className="rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm text-slate-800" />
    </label>
  );
}

export function FilterBar({ children }: { children: ReactNode }) {
  return <div className="mb-3 flex flex-wrap items-end gap-3">{children}</div>;
}

// ------------------------------------------------------------------ states
export function Loading({ label = "Loading…" }: { label?: string }) {
  return <div className="py-8 text-center text-sm text-slate-500" role="status">{label}</div>;
}

export function Empty({ children = "Nothing to show yet." }: { children?: ReactNode }) {
  return <div className="rounded-md border border-dashed border-slate-300 py-8 text-center text-sm text-slate-500">{children}</div>;
}

export function ErrorBox({ error, onDismiss }: { error: unknown; onDismiss?: () => void }) {
  const e = error instanceof ApiError ? error : null;
  const message = e?.message ?? (error instanceof Error ? error.message : "Something went wrong.");
  const reasons = e?.details && Array.isArray((e.details as { reasons?: unknown }).reasons)
    ? ((e.details as { reasons: unknown[] }).reasons) : null;
  return (
    <div role="alert" className="flex gap-2.5 rounded-xl border border-red-200 bg-red-50/90 px-3 py-2.5 text-sm text-red-800">
      <IconAlert size={16} className="mt-0.5 shrink-0 text-red-500" />
      <div className="min-w-0 flex-1">
        <div className="font-medium">{e ? `${e.code}: ` : ""}{message}</div>
        {reasons && (
          <ul className="mt-1 list-disc pl-5">
            {reasons.map((r, i) => <li key={i}>{typeof r === "string" ? r
              : (r as { message?: string }).message ?? JSON.stringify(r)}</li>)}
          </ul>
        )}
        {e?.correlationId && <div className="mt-1 text-xs text-red-600">Reference: {e.correlationId}</div>}
      </div>
      {onDismiss && (
        <button type="button" aria-label="Dismiss" onClick={onDismiss}
          className="-my-0.5 h-fit rounded-md p-0.5 text-red-400 transition hover:bg-red-100 hover:text-red-700"><IconX size={14} /></button>
      )}
    </div>
  );
}

/** Renders loading / error / empty / data for a query. */
export function QueryView<T>({ q, children, isEmpty, empty }: { q: UseQueryResult<T>; children: (data: T) => ReactNode;
  isEmpty?: (data: T) => boolean; empty?: ReactNode }) {
  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorBox error={q.error} />;
  if (isEmpty?.(q.data)) return <Empty>{empty}</Empty>;
  return <>{children(q.data)}</>;
}

// ------------------------------------------------------------------ table
export function Table({ head, children, dense }: { head: ReactNode[]; children: ReactNode; dense?: boolean }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-left text-sm">
        <thead>
          <tr className="border-b border-slate-200 text-xs uppercase tracking-wide text-slate-500">
            {head.map((h, i) => <th key={i} className={cx("whitespace-nowrap px-2 font-medium", dense ? "py-1.5" : "py-2")}>{h}</th>)}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">{children}</tbody>
      </table>
    </div>
  );
}

export function Td({ children, className, title }: { children?: ReactNode; className?: string; title?: string }) {
  return <td title={title} className={cx("px-2 py-2 align-top", className)}>{children}</td>;
}

// ------------------------------------------------------------------ tabs & drawer
export function Tabs<K extends string>({ tabs, active, onChange }: { tabs: { key: K; label: ReactNode }[];
  active: K; onChange: (k: K) => void }) {
  return (
    <div role="tablist" className="mb-4 flex flex-wrap gap-1 border-b border-slate-200">
      {tabs.map((t) => (
        <button key={t.key} role="tab" aria-selected={t.key === active} onClick={() => onChange(t.key)}
          className={cx("-mb-px border-b-2 px-3 py-2 text-sm font-medium",
            t.key === active ? "border-accent-600 text-accent-800" : "border-transparent text-slate-500 hover:text-slate-800")}>
          {t.label}
        </button>
      ))}
    </div>
  );
}

export function Drawer({ open, onClose, title, children }: { open: boolean; onClose: () => void; title: ReactNode;
  children: ReactNode }) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-40 flex justify-end" role="dialog" aria-modal="true">
      <button aria-label="Close" className="absolute inset-0 bg-slate-900/30 backdrop-blur-[2px]" onClick={onClose} />
      <div className="relative z-10 h-full w-full max-w-xl animate-slide-in overflow-y-auto bg-white shadow-2xl">
        <div className="sticky top-0 z-10 flex items-center justify-between border-b border-slate-200/80 bg-white/90 px-5 py-3 backdrop-blur">
          <h2 className="text-base font-semibold tracking-tight">{title}</h2>
          <Button variant="ghost" onClick={onClose}>Close</Button>
        </div>
        <div className="p-5">{children}</div>
      </div>
    </div>
  );
}

export function KeyValue({ items }: { items: [ReactNode, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1.5 text-sm">
      {items.map(([k, v], i) => (
        <div key={i} className="contents">
          <dt className="text-slate-500">{k}</dt>
          <dd className="text-slate-900">{v ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}

export function DataNote() {
  return (
    <div className="border-b border-amber-200 bg-amber-50 px-4 py-1.5 text-xs text-amber-900">
      Prototype on the challenge's <strong>synthetic</strong> data. Figures are not real company data. Calls are
      simulated in the browser: no phone call is placed.
    </div>
  );
}

export function Pager({ total, limit, offset, onChange }: { total: number; limit: number; offset: number;
  onChange: (offset: number) => void }) {
  const end = Math.min(offset + limit, total);
  return (
    <div className="mt-3 flex items-center justify-between text-sm text-slate-600">
      <span>{total ? `${offset + 1}–${end} of ${total}` : "0 rows"}</span>
      <div className="flex gap-2">
        <Button disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>Previous</Button>
        <Button disabled={end >= total} onClick={() => onChange(offset + limit)}>Next</Button>
      </div>
    </div>
  );
}
