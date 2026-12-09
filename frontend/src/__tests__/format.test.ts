import { describe, expect, it } from "vitest";
import { date, dueText, humanize, inr, languageName, num, pct } from "../lib/format";

describe("format", () => {
  it("formats rupees with Indian grouping and paise", () => {
    expect(inr("1096.00")).toBe("₹1,096.00");
    expect(inr(1234567.5)).toBe("₹12,34,567.50");
    expect(inr(null)).toBe("—");
    expect(inr("not a number")).toBe("—");
  });
  it("formats counts and ratios", () => {
    expect(num(100000)).toBe("1,00,000");
    expect(num(null)).toBe("—");
    expect(pct(0.125, 1)).toBe("12.5%");
    expect(pct(null)).toBe("—");
  });
  it("humanizes enum values", () => {
    expect(humanize("INVENTORY_CONSTRAINED")).toBe("Inventory constrained");
    expect(humanize(null)).toBe("—");
  });
  it("describes due dates", () => {
    expect(dueText(-14)).toBe("14 d overdue");
    expect(dueText(0)).toBe("due today");
    expect(dueText(3)).toBe("due in 3 d");
  });
  it("shows business dates in IST without shifting the day", () => {
    expect(date("2026-11-20")).toBe("20 Nov 2026");
  });
  it("names languages", () => {
    expect(languageName("or")).toBe("Odia");
    expect(languageName("hi-Latn")).toContain("Hinglish");
    expect(languageName("xx")).toBe("xx");
  });
});
