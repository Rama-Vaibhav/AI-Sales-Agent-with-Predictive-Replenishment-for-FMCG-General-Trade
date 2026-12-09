/** Display formatting. All times are shown in IST (the business timezone). */

const TZ = "Asia/Kolkata";
const inrFmt = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 2 });
const numFmt = new Intl.NumberFormat("en-IN");

export function inr(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n) ? inrFmt.format(n) : "—";
}

export function num(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : numFmt.format(value);
}

export function pct(ratio: number | null | undefined, digits = 0): string {
  return ratio === null || ratio === undefined ? "—" : `${(ratio * 100).toFixed(digits)}%`;
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("en-IN", { timeZone: TZ, day: "numeric", month: "short", year: "numeric",
    hour: "2-digit", minute: "2-digit", hour12: false });
}

export function date(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso.length === 10 ? `${iso}T00:00:00+05:30` : iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString("en-IN", { timeZone: TZ, day: "numeric", month: "short", year: "numeric" });
}

export function time(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso
    : d.toLocaleTimeString("en-IN", { timeZone: TZ, hour: "2-digit", minute: "2-digit", hour12: false });
}

/** "INVENTORY_CONSTRAINED" -> "Inventory constrained" */
export function humanize(value: string | null | undefined): string {
  if (!value) return "—";
  const s = value.replace(/_/g, " ").toLowerCase();
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function dueText(daysUntilDue: number | null | undefined): string {
  if (daysUntilDue === null || daysUntilDue === undefined) return "—";
  if (daysUntilDue < 0) return `${-daysUntilDue} d overdue`;
  if (daysUntilDue === 0) return "due today";
  return `due in ${daysUntilDue} d`;
}

export const LANGUAGE_NAMES: Record<string, string> = {
  en: "English", hi: "Hindi", "hi-Latn": "Hinglish (romanised Hindi)", mr: "Marathi", ta: "Tamil", te: "Telugu",
  kn: "Kannada", ml: "Malayalam", bn: "Bengali", as: "Assamese", gu: "Gujarati", or: "Odia",
};

export function languageName(code: string | null | undefined): string {
  if (!code) return "—";
  return LANGUAGE_NAMES[code] ?? code;
}
