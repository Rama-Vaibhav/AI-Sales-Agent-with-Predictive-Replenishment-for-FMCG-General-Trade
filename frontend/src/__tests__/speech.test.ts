import { describe, expect, it } from "vitest";
import { base64ToBlob, extensionFor, normaliseConfidence, recognitionLocale, synthesisLocale } from "../voice/speech";

describe("speech helpers", () => {
  it("recognises Hindi in Latin script for the rule-based engine, native locales for Claude", () => {
    expect(recognitionLocale("hi-Latn", "rule_based")).toBe("en-IN");
    expect(recognitionLocale("hi", "rule_based")).toBe("en-IN");
    expect(recognitionLocale("hi", "anthropic")).toBe("hi-IN");
    expect(recognitionLocale("ta", "rule_based")).toBe("ta-IN");
    expect(recognitionLocale("or", "anthropic")).toBe("or-IN");
  });
  it("maps reply languages to voices", () => {
    expect(synthesisLocale("hi-Latn")).toBe("hi-IN");
    expect(synthesisLocale("unknown")).toBe("en-IN");
  });
  it("treats a zero or missing browser confidence as unknown, not as 'not heard'", () => {
    expect(normaliseConfidence(0)).toBeNull();
    expect(normaliseConfidence(undefined)).toBeNull();
    expect(normaliseConfidence(0.82)).toBe(0.82);
    expect(normaliseConfidence(1.4)).toBe(1);
  });
  it("names uploads by recording type", () => {
    expect(extensionFor("audio/webm;codecs=opus")).toBe("webm");
    expect(extensionFor("audio/ogg;codecs=opus")).toBe("ogg");
    expect(extensionFor("audio/mp4")).toBe("m4a");
  });
  it("decodes base64 audio", async () => {
    const blob = base64ToBlob(btoa("RIFF"), "audio/wav");
    expect(blob.type).toBe("audio/wav");
    expect(blob.size).toBe(4);
  });
});
