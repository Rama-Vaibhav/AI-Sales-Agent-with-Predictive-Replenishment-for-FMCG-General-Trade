/** Speech in the browser: Web Speech API (browser mode), MediaRecorder push-to-talk (Sarvam mode) and playback.
 *
 * Browser recognition locale: the rule-based engine understands romanised Hindi and English, and Chrome's hi-IN
 * recogniser writes Devanagari, so in rule-based mode Hindi/Hinglish speech is recognised with en-IN (Latin
 * script). With an AI engine every language uses its own locale.
 */

export const BCP47: Record<string, string> = {
  en: "en-IN", hi: "hi-IN", "hi-Latn": "hi-IN", mr: "mr-IN", ta: "ta-IN", te: "te-IN", kn: "kn-IN", ml: "ml-IN",
  bn: "bn-IN", as: "as-IN", gu: "gu-IN", or: "or-IN",
};

export function recognitionLocale(language: string, engine: string): string {
  if (engine === "rule_based" && (language === "hi" || language === "hi-Latn" || language === "en")) return "en-IN";
  return BCP47[language] ?? "en-IN";
}

export function synthesisLocale(language: string): string {
  return BCP47[language] ?? "en-IN";
}

// ---------------------------------------------------------------- browser recognition
interface RecognitionResultLike { transcript: string; confidence: number }
interface RecognitionLike {
  lang: string;
  interimResults: boolean;
  maxAlternatives: number;
  continuous: boolean;
  onresult: ((e: { results: ArrayLike<ArrayLike<RecognitionResultLike>> }) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

function recognitionCtor(): (new () => RecognitionLike) | null {
  const w = window as unknown as { SpeechRecognition?: new () => RecognitionLike;
    webkitSpeechRecognition?: new () => RecognitionLike };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

export function browserRecognitionAvailable(): boolean {
  return typeof window !== "undefined" && recognitionCtor() !== null;
}

export interface Heard {
  text: string;
  /** null when the browser gives none (some platforms report 0 for every final result) */
  confidence: number | null;
}

export function normaliseConfidence(c: number | undefined): number | null {
  if (c === undefined || !Number.isFinite(c) || c <= 0) return null;
  return Math.min(1, c);
}

/** Listen once. Resolves with the transcript (empty if nothing was heard). `stop()` ends listening early. */
export function listenOnce(locale: string): { result: Promise<Heard>; stop: () => void } {
  const Ctor = recognitionCtor();
  if (!Ctor) {
    return { result: Promise.reject(new Error("This browser has no speech recognition.")), stop: () => {} };
  }
  const rec = new Ctor();
  rec.lang = locale;
  rec.interimResults = false;
  rec.maxAlternatives = 1;
  rec.continuous = false;
  const result = new Promise<Heard>((resolve, reject) => {
    let heard: Heard = { text: "", confidence: null };
    rec.onresult = (e) => {
      const alt = e.results[0]?.[0];
      if (alt) heard = { text: alt.transcript.trim(), confidence: normaliseConfidence(alt.confidence) };
    };
    rec.onerror = (e) => {
      if (e.error === "no-speech" || e.error === "aborted") return; // resolved as empty on end
      reject(new Error(e.error === "not-allowed" ? "Microphone permission was denied."
        : e.error === "language-not-supported" ? `The browser cannot recognise ${locale}.`
          : `Speech recognition error: ${e.error}`));
    };
    rec.onend = () => resolve(heard);
  });
  rec.start();
  return { result, stop: () => rec.stop() };
}

// ---------------------------------------------------------------- browser synthesis
export function browserVoiceFor(locale: string): SpeechSynthesisVoice | null {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) return null;
  const voices = window.speechSynthesis.getVoices();
  const lang = locale.toLowerCase();
  return voices.find((v) => v.lang.toLowerCase() === lang)
    ?? voices.find((v) => v.lang.toLowerCase().startsWith(lang.split("-")[0])) ?? null;
}

/** Speak with the browser. Returns false when no voice exists for the language (the reply stays text-only). */
export function speakInBrowser(text: string, locale: string): boolean {
  const voice = browserVoiceFor(locale);
  if (!voice) return false;
  const u = new SpeechSynthesisUtterance(text);
  u.voice = voice;
  u.lang = voice.lang;
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(u);
  return true;
}

// ---------------------------------------------------------------- recording (Sarvam mode)
export const MAX_RECORDING_MS = 25_000; // Sarvam's synchronous STT is meant for clips under ~30 s

export function pickRecordingMime(): string {
  if (typeof MediaRecorder === "undefined") return "";
  for (const m of ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"]) {
    if (MediaRecorder.isTypeSupported(m)) return m;
  }
  return "";
}

export interface Recording {
  stop: () => Promise<Blob>;
  cancel: () => void;
  /** the microphone stream being recorded, so the page can show its level */
  stream?: MediaStream;
}

export async function startRecording(): Promise<Recording> {
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
    throw new Error("This browser cannot record audio.");
  }
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const mime = pickRecordingMime();
  const rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
  const chunks: BlobPart[] = [];
  rec.ondataavailable = (e) => e.data.size && chunks.push(e.data);
  const done = new Promise<Blob>((resolve) => {
    rec.onstop = () => {
      stream.getTracks().forEach((t) => t.stop());
      resolve(new Blob(chunks, { type: rec.mimeType || mime || "audio/webm" }));
    };
  });
  rec.start();
  const timer = window.setTimeout(() => rec.state !== "inactive" && rec.stop(), MAX_RECORDING_MS);
  return {
    stream,
    stop: () => {
      window.clearTimeout(timer);
      if (rec.state !== "inactive") rec.stop();
      return done;
    },
    cancel: () => {
      window.clearTimeout(timer);
      chunks.length = 0;
      if (rec.state !== "inactive") rec.stop();
    },
  };
}

export function extensionFor(mime: string): string {
  if (mime.includes("ogg")) return "ogg";
  if (mime.includes("mp4")) return "m4a";
  if (mime.includes("wav")) return "wav";
  return "webm";
}

// ---------------------------------------------------------------- playback
export function base64ToBlob(b64: string, mime: string): Blob {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
  return new Blob([bytes], { type: mime });
}

/** Play base64 clips one after another. Aborting the signal stops playback at once (e.g. the retailer barges in).
 * `onClip` sees each audio element as it starts (the page reads its position for the voice orb). */
export async function playClips(clips: string[], mime: string, signal?: AbortSignal,
  onClip?: (audio: HTMLAudioElement, index: number) => void): Promise<void> {
  for (const [index, clip] of clips.entries()) {
    if (signal?.aborted) return;
    const url = URL.createObjectURL(base64ToBlob(clip, mime));
    try {
      await new Promise<void>((resolve, reject) => {
        const audio = new Audio(url);
        try { onClip?.(audio, index); } catch { /* the level display is optional: playback goes on */ }
        const stop = () => { audio.pause(); resolve(); };
        signal?.addEventListener("abort", stop, { once: true });
        audio.onended = () => { signal?.removeEventListener("abort", stop); resolve(); };
        audio.onerror = () => { signal?.removeEventListener("abort", stop); reject(new Error("The browser could not play the audio.")); };
        audio.play().catch(reject);
      });
    } finally {
      URL.revokeObjectURL(url);
    }
  }
}
