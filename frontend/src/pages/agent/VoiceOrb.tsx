/** The voice orb: a canvas animation of what the agent is doing, in four states.
 *
 *  idle         slow breathing glow (no call, or waiting for the retailer)
 *  listening    green, with rings and a level ring that follow the microphone
 *  processing   violet, with two orbiting arcs (transcribing, thinking, connecting)
 *  speaking     blue, with a level ring that follows the agent's reply as it plays
 *
 * It follows a live audio level when the page has one, and otherwise moves on its own. It only reads levels:
 * it never changes what is recorded or played. With "reduce motion" set, it holds still and only changes colour.
 */
import { useEffect, useRef, type RefObject } from "react";
import { cx } from "../../components/ui";

export type OrbMode = "idle" | "listening" | "processing" | "speaking";
export const ORB_MODES: OrbMode[] = ["idle", "listening", "processing", "speaking"];
export const ORB_LABEL: Record<OrbMode, string> = {
  idle: "Idle", listening: "Listening", processing: "Processing", speaking: "Speaking",
};

/** Which state the orb shows for a dashboard phase. */
export function orbModeFor(phase: string | null, browserSpeaking = false): OrbMode {
  if (phase === "recording" || phase === "listening") return "listening";
  if (phase === "speaking" || browserSpeaking) return "speaking";
  return phase ? "processing" : "idle";
}

type RGB = [number, number, number];
const PALETTE: Record<OrbMode, [RGB, RGB, RGB]> = {
  idle: [[99, 102, 241], [139, 92, 246], [56, 189, 248]], // indigo, violet, sky
  listening: [[52, 211, 153], [45, 212, 191], [34, 211, 238]], // emerald, teal, cyan
  processing: [[167, 139, 250], [232, 121, 249], [129, 140, 248]], // violet, fuchsia, indigo
  speaking: [[96, 165, 250], [34, 211, 238], [129, 140, 248]], // blue, cyan, indigo
};
const SPEED: Record<OrbMode, number> = { idle: 0.35, listening: 0.9, processing: 1.9, speaking: 1.15 };
/** how strongly the three blobs add up: lower keeps the calm state coloured instead of white */
const BODY: Record<OrbMode, number> = { idle: 0.5, listening: 0.58, processing: 0.6, speaking: 0.6 };

/** The level the orb uses when no audio is available (0..1): a smooth, irregular motion for each state. */
export function syntheticLevel(mode: OrbMode, t: number): number {
  const wander = (Math.sin(t * 5.1) + Math.sin(t * 7.7 + 1.3) + Math.sin(t * 11.3 + 2.1)) / 3; // -1..1
  switch (mode) {
    case "idle": return 0.06 + 0.04 * Math.sin(t * 1.3);
    case "processing": return 0.16 + 0.05 * Math.sin(t * 3.2);
    case "listening": return 0.24 + 0.18 * (wander * 0.5 + 0.5);
    case "speaking": return 0.26 + 0.42 * Math.abs(Math.sin(t * 6.3) * Math.sin(t * 2.9 + 1));
  }
}

const rgba = (c: RGB, a: number) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${Math.max(0, Math.min(1, a)).toFixed(3)})`;

function drawOrb(ctx: CanvasRenderingContext2D, w: number, h: number, p: number, t: number, lv: number, col: RGB[],
  mode: OrbMode) {
  ctx.clearRect(0, 0, w, h);
  const cx = w / 2;
  const cy = h / 2;
  const S = Math.min(w, h);
  const R = S * 0.25;
  const [c1, c2, c3] = col;

  // glow
  const gR = Math.min(S * 0.5, R * (1.6 + lv * 0.45));
  const glow = ctx.createRadialGradient(cx, cy, R * 0.4, cx, cy, gR);
  glow.addColorStop(0, rgba(c2, 0.42 + lv * 0.25));
  glow.addColorStop(0.55, rgba(c1, 0.1 + lv * 0.12));
  glow.addColorStop(1, rgba(c1, 0));
  ctx.fillStyle = glow;
  ctx.beginPath();
  ctx.arc(cx, cy, gR, 0, Math.PI * 2);
  ctx.fill();

  // a faint guide ring
  ctx.lineWidth = 1;
  ctx.strokeStyle = "rgba(255,255,255,0.07)";
  ctx.beginPath();
  ctx.arc(cx, cy, R * 1.17, 0, Math.PI * 2);
  ctx.stroke();

  // listening: rings that travel outwards
  if (mode === "listening") {
    for (let k = 0; k < 3; k += 1) {
      const q = (t * 0.55 + k / 3) % 1;
      ctx.strokeStyle = rgba(c1, (1 - q) * (0.16 + lv * 0.3));
      ctx.lineWidth = 1.25;
      ctx.beginPath();
      ctx.arc(cx, cy, R * (1.08 + q * (0.5 + lv * 0.3)), 0, Math.PI * 2);
      ctx.stroke();
    }
  }

  // listening and speaking: a ring of level bars
  if (mode === "listening" || mode === "speaking") {
    const bars = 60;
    ctx.lineCap = "round";
    ctx.lineWidth = Math.max(1.5, S / 110);
    for (let i = 0; i < bars; i += 1) {
      const a = (i / bars) * Math.PI * 2 + p * 0.12;
      const shape = 0.5 + 0.5 * Math.sin(i * 0.9 + t * 5) * Math.sin(i * 0.37 - t * 2.3);
      const r0 = R * 1.2;
      const len = R * (0.03 + lv * 0.4 * shape);
      ctx.strokeStyle = rgba([c1, c2, c3][i % 3], 0.3 + 0.55 * shape * Math.min(1, lv * 1.8));
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a) * r0, cy + Math.sin(a) * r0);
      ctx.lineTo(cx + Math.cos(a) * (r0 + len), cy + Math.sin(a) * (r0 + len));
      ctx.stroke();
    }
  }

  // processing: two arcs orbiting the core
  if (mode === "processing") {
    ctx.lineCap = "round";
    ctx.lineWidth = Math.max(2, S / 90);
    for (let k = 0; k < 2; k += 1) {
      const a = t * 2.4 + k * Math.PI;
      ctx.strokeStyle = rgba(k ? c3 : c2, 0.9);
      ctx.beginPath();
      ctx.arc(cx, cy, R * 1.3, a, a + 1.05);
      ctx.stroke();
    }
  }

  // the liquid core: three soft blobs, mixed additively
  ctx.save();
  ctx.globalCompositeOperation = "lighter";
  const amp = 0.03 + lv * 0.16 + (mode === "processing" ? 0.03 : 0);
  const cols = [c1, c2, c3];
  for (let i = 0; i < 3; i += 1) {
    ctx.beginPath();
    const steps = 84;
    for (let j = 0; j <= steps; j += 1) {
      const a = (j / steps) * Math.PI * 2;
      const wob = Math.sin(3 * a + p * 1.7 + i * 2.1) * 0.55 + Math.sin(5 * a - p * 1.1 + i * 1.3) * 0.3
        + Math.sin(2 * a + p * 0.6 + i) * 0.35;
      const r = R * (0.9 + i * 0.03) * (1 + amp * wob);
      const x = cx + Math.cos(a) * r;
      const y = cy + Math.sin(a) * r;
      if (j) ctx.lineTo(x, y); else ctx.moveTo(x, y);
    }
    ctx.closePath();
    const ox = Math.cos(p * 0.8 + i * 2.1) * R * 0.38;
    const oy = Math.sin(p * 0.8 + i * 2.1) * R * 0.38;
    const fill = ctx.createRadialGradient(cx + ox, cy + oy, 0, cx, cy, R * 1.25);
    fill.addColorStop(0, rgba(cols[i], BODY[mode]));
    fill.addColorStop(1, rgba(cols[(i + 1) % 3], 0.06));
    ctx.fillStyle = fill;
    ctx.fill();
  }
  ctx.restore();

  // depth: darker rim, glassy highlight
  const rim = ctx.createRadialGradient(cx, cy, R * 0.55, cx, cy, R * 1.05);
  rim.addColorStop(0, "rgba(11,14,34,0)");
  rim.addColorStop(1, "rgba(11,14,34,0.28)");
  ctx.fillStyle = rim;
  ctx.beginPath();
  ctx.arc(cx, cy, R * 0.98, 0, Math.PI * 2);
  ctx.fill();
  const hx = cx - R * 0.32;
  const hy = cy - R * 0.4;
  const shine = ctx.createRadialGradient(hx, hy, 0, hx, hy, R * 0.8);
  shine.addColorStop(0, "rgba(255,255,255,0.38)");
  shine.addColorStop(1, "rgba(255,255,255,0)");
  ctx.fillStyle = shine;
  ctx.beginPath();
  ctx.arc(cx, cy, R * 0.92, 0, Math.PI * 2);
  ctx.fill();
}

export function VoiceOrb({ mode, level, className }: {
  mode: OrbMode;
  /** returns the live level (0..1), or null when there is none */
  level?: RefObject<(() => number | null) | null>;
  className?: string;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const modeRef = useRef(mode);
  useEffect(() => { modeRef.current = mode; }, [mode]);

  useEffect(() => {
    const el = canvas.current;
    const ctx = el?.getContext?.("2d");
    if (!el || !ctx || typeof requestAnimationFrame !== "function") return;
    const still = typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const st = { w: 0, h: 0, phase: 0, speed: SPEED[modeRef.current], lv: 0,
      col: PALETTE[modeRef.current].map((c) => [...c]) as RGB[], drawn: "" };
    const fit = () => {
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const box = el.getBoundingClientRect();
      st.w = box.width;
      st.h = box.height;
      el.width = Math.max(1, Math.round(box.width * dpr));
      el.height = Math.max(1, Math.round(box.height * dpr));
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      st.drawn = "";
    };
    fit();
    const ro = typeof ResizeObserver === "function" ? new ResizeObserver(fit) : null;
    ro?.observe(el);

    let raf = 0;
    let last = performance.now();
    const frame = (now: number) => {
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      const m = modeRef.current;
      const k = 1 - Math.exp(-dt * 5);
      st.col.forEach((c, i) => { for (let j = 0; j < 3; j += 1) c[j] += (PALETTE[m][i][j] - c[j]) * k; });
      if (still) {
        // hold still: redraw only while the colour is changing
        const key = `${m}:${st.col.map((c) => c.map((x) => x | 0).join(",")).join(";")}:${st.w}`;
        if (key !== st.drawn) { drawOrb(ctx, st.w, st.h, 0.6, 0, 0.08, st.col, m); st.drawn = key; }
      } else {
        st.speed += (SPEED[m] - st.speed) * k;
        st.phase += dt * st.speed;
        let real: number | null = null;
        if (m === "listening" || m === "speaking") {
          try { real = level?.current?.() ?? null; } catch { real = null; }
        }
        const want = real ?? syntheticLevel(m, now / 1000);
        st.lv += (want - st.lv) * (1 - Math.exp(-dt * (want > st.lv ? 18 : 6)));
        drawOrb(ctx, st.w, st.h, st.phase, now / 1000, st.lv, st.col, m);
      }
      raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);
    return () => { cancelAnimationFrame(raf); ro?.disconnect(); };
  }, [level]);

  return <canvas ref={canvas} aria-hidden="true" className={cx("block size-full", className)} />;
}

const RAIL_ON: Record<OrbMode, string> = {
  idle: "bg-white/12 text-white ring-white/20",
  listening: "bg-emerald-400/15 text-emerald-200 ring-emerald-300/30",
  processing: "bg-violet-400/15 text-violet-200 ring-violet-300/30",
  speaking: "bg-sky-400/15 text-sky-200 ring-sky-300/30",
};
const DOT_ON: Record<OrbMode, string> = {
  idle: "bg-white", listening: "bg-emerald-300", processing: "bg-violet-300", speaking: "bg-sky-300",
};

/** The four states side by side, the current one lit. */
export function StateRail({ mode }: { mode: OrbMode }) {
  return (
    <ol className="flex items-center gap-0.5 rounded-full bg-white/[0.04] p-1 ring-1 ring-white/10" aria-label="Agent state">
      {ORB_MODES.map((m) => {
        const on = m === mode;
        return (
          <li key={m} aria-current={on ? "step" : undefined}
            className={cx("flex flex-auto items-center justify-center gap-1 whitespace-nowrap rounded-full px-1.5 py-1 text-[11px] font-medium ring-1 transition-colors duration-300",
              on ? RAIL_ON[m] : "text-white/40 ring-transparent")}>
            <span aria-hidden className={cx("size-1.5 shrink-0 rounded-full transition-colors duration-300", on ? DOT_ON[m] : "bg-white/25")} />
            {ORB_LABEL[m]}
          </li>
        );
      })}
    </ol>
  );
}
