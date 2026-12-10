/** Audio levels for the voice orb.
 *
 * Read-only taps: nothing here changes what is recorded, uploaded or played.
 *  - microphone: an analyser on the recording's own stream (not connected to the speakers);
 *  - agent reply: the clip is decoded a second time, aside, into a loudness envelope that is read at the audio
 *    element's current time. The element itself plays exactly as before.
 * Every function returns null when the browser cannot do it, and the orb then animates on its own.
 */
import { base64ToBlob } from "./speech";

export interface Meter {
  /** loudness now, 0..1; null when unknown */
  level: () => number | null;
  close: () => void;
}

type AudioContextCtor = typeof AudioContext;
let shared: AudioContext | null = null;

/** One audio context for the page (browsers limit how many can exist). Call it during a click so it may start. */
export function sharedAudioContext(): AudioContext | null {
  if (typeof window === "undefined") return null;
  const Ctor = (window.AudioContext
    ?? (window as unknown as { webkitAudioContext?: AudioContextCtor }).webkitAudioContext) as AudioContextCtor | undefined;
  if (!Ctor) return null;
  try {
    shared ??= new Ctor();
    if (shared.state === "suspended") void shared.resume().catch(() => undefined);
    return shared;
  } catch {
    return null;
  }
}

/** Root mean square of 8-bit time-domain samples (128 is silence), 0..1. */
export function rmsOfBytes(samples: Uint8Array): number {
  if (!samples.length) return 0;
  let sum = 0;
  for (let i = 0; i < samples.length; i += 1) {
    const v = (samples[i] - 128) / 128;
    sum += v * v;
  }
  return Math.sqrt(sum / samples.length);
}

/** Speech sits around 0.02–0.25 RMS: this curve puts a normal voice near the middle of the orb's range. */
export function micLevel(rms: number): number {
  return Math.min(1, Math.sqrt(Math.max(0, rms)) * 1.8);
}

/** The live level of a microphone stream. */
export function streamMeter(stream: MediaStream | undefined): Meter | null {
  if (!stream || !stream.getAudioTracks().length) return null;
  const ctx = sharedAudioContext();
  if (!ctx) return null;
  try {
    const source = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 512;
    source.connect(analyser); // analysis only: nothing is routed to the speakers
    const buf = new Uint8Array(analyser.fftSize);
    return {
      level: () => {
        if (ctx.state !== "running") return null;
        analyser.getByteTimeDomainData(buf);
        return micLevel(rmsOfBytes(buf));
      },
      close: () => {
        try { source.disconnect(); } catch { /* already disconnected */ }
      },
    };
  } catch {
    return null;
  }
}

export const ENVELOPE_WINDOW = 1024;

/** Loudness per window of samples, scaled so the loud parts of the clip come out close to 1. */
export function envelope(samples: Float32Array, windowSize = ENVELOPE_WINDOW): Float32Array {
  const n = Math.ceil(samples.length / windowSize);
  const out = new Float32Array(n);
  for (let w = 0; w < n; w += 1) {
    const start = w * windowSize;
    const end = Math.min(samples.length, start + windowSize);
    let sum = 0;
    for (let i = start; i < end; i += 1) sum += samples[i] * samples[i];
    out[w] = Math.sqrt(sum / Math.max(1, end - start));
  }
  const sorted = Array.from(out).sort((a, b) => a - b);
  const loud = sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.95))] ?? 0;
  if (loud > 0) for (let w = 0; w < n; w += 1) out[w] = Math.min(1, out[w] / loud);
  return out;
}

export interface ClipEnvelope { env: Float32Array; rate: number }

/** Decode a base64 clip aside and measure it. Resolves to null when the browser cannot decode it. */
export async function clipEnvelope(b64: string, mime: string): Promise<ClipEnvelope | null> {
  try {
    if (typeof window === "undefined") return null;
    const Offline = (window.OfflineAudioContext
      ?? (window as unknown as { webkitOfflineAudioContext?: typeof OfflineAudioContext }).webkitOfflineAudioContext);
    if (!Offline) return null;
    const ctx = new Offline(1, 1, 44_100);
    const audio = await ctx.decodeAudioData(await base64ToBlob(b64, mime).arrayBuffer());
    return { env: envelope(audio.getChannelData(0)), rate: audio.sampleRate };
  } catch {
    return null;
  }
}

/** The level of a playing audio element, read from its clip's envelope at the element's current time. */
export function playbackMeter(el: HTMLAudioElement, measured: Promise<ClipEnvelope | null>): Meter {
  let data: ClipEnvelope | null = null;
  let closed = false;
  void measured.then((d) => { if (!closed) data = d; });
  return {
    level: () => {
      if (el.paused || el.ended) return 0;
      if (!data) return null;
      const i = Math.floor((el.currentTime * data.rate) / ENVELOPE_WINDOW);
      return data.env[i] ?? 0;
    },
    close: () => { closed = true; },
  };
}
