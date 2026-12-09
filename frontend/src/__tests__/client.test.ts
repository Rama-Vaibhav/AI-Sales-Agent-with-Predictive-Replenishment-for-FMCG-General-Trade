import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, parseError, qs } from "../api/client";

afterEach(() => vi.restoreAllMocks());

describe("qs", () => {
  it("drops empty values and encodes the rest", () => {
    expect(qs({ a: "x y", b: "", c: null, d: undefined, e: 0, f: false })).toBe("?a=x%20y&e=0&f=false");
    expect(qs({})).toBe("");
  });
});

describe("errors", () => {
  it("reads the server's error envelope", async () => {
    const res = new Response(JSON.stringify({ error: { code: "NOT_ELIGIBLE", message: "R001 cannot be called now",
      details: { reasons: [{ message: "Do not call" }] }, correlation_id: "abc" } }), { status: 409 });
    const e = await parseError(res);
    expect(e).toBeInstanceOf(ApiError);
    expect([e.status, e.code, e.message, e.correlationId]).toEqual([409, "NOT_ELIGIBLE", "R001 cannot be called now", "abc"]);
  });
  it("handles FastAPI validation errors", async () => {
    const res = new Response(JSON.stringify({ detail: [{ loc: ["body", "text"], msg: "Field required" }] }), { status: 422 });
    const e = await parseError(res);
    expect(e.code).toBe("INVALID_REQUEST");
  });
  it("turns a network failure into a clear message", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("Failed to fetch"));
    await expect(api.get("/health")).rejects.toMatchObject({ code: "NETWORK" });
  });
  it("sends JSON bodies to /api", async () => {
    const spy = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    await api.post("/calls/1/message", { text: "haan" });
    const [url, init] = spy.mock.calls[0];
    expect(url).toBe("/api/calls/1/message");
    expect((init as RequestInit).method).toBe("POST");
    expect((init as RequestInit).body).toBe(JSON.stringify({ text: "haan" }));
  });
});
