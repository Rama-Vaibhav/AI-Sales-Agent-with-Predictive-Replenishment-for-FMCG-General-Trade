/** Pretty-printed JSON on a dark block, with keys, strings, numbers and literals in their own colours.
 * Built from text nodes, so nothing in the data is ever read as HTML. */
import { useMemo, type ReactNode } from "react";
import { cx } from "../../components/ui";

const TOKEN = /("(?:\\.|[^"\\])*")(\s*:)?|\b(true|false|null)\b|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/g;

export function jsonTokens(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let key = 0;
  for (const m of text.matchAll(TOKEN)) {
    const at = m.index ?? 0;
    if (at > last) out.push(text.slice(last, at));
    if (m[1] !== undefined) {
      out.push(<span key={key++} className={m[2] ? "text-sky-300" : "text-emerald-300"}>{m[1]}</span>);
      if (m[2]) out.push(m[2]);
    } else {
      out.push(<span key={key++} className={m[3] ? "text-violet-300" : "text-amber-200"}>{m[0]}</span>);
    }
    last = at + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

export function JsonBlock({ value, className }: { value: unknown; className?: string }) {
  const text = JSON.stringify(value ?? {}, null, 2);
  const tokens = useMemo(() => jsonTokens(text), [text]);
  return (
    <pre className={cx("scroll-thin overflow-auto rounded-xl bg-ink p-3 font-mono text-[11px] leading-relaxed text-slate-400",
      "ring-1 ring-slate-900/10", className)}>{tokens}</pre>
  );
}
