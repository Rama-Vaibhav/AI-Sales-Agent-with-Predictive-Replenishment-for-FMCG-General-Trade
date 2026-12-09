import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ApiError } from "../api/client";
import { ModeBadge } from "../components/Layout";
import { ErrorBox, StatusBadge, statusTone } from "../components/ui";
import { tileValue } from "../pages/Overview";

describe("components", () => {
  it("labels the engine so the fallback is never silent", () => {
    render(<><ModeBadge engine="rule_based" /><ModeBadge engine="gemini" /><ModeBadge engine="anthropic" /></>);
    expect(screen.getByText("RULE-BASED MODE")).toBeInTheDocument();
    expect(screen.getByText("AI MODE (Gemini)")).toBeInTheDocument();
    expect(screen.getByText("AI MODE (Claude)")).toBeInTheDocument();
  });
  it("reserves status colours for meaning", () => {
    expect(statusTone("OVERDUE")).toBe("warning");
    expect(statusTone("INVENTORY_CONSTRAINED")).toBe("warning");
    expect(statusTone("Out of stock")).toBe("critical");
    expect(statusTone("CONFIRMED")).toBe("good");
    expect(statusTone("NOT_DUE")).toBe("neutral");
  });
  it("status badges carry a text label, not colour alone", () => {
    render(<StatusBadge status="OVERDUE" />);
    expect(screen.getByText("Overdue")).toBeInTheDocument();
  });
  it("shows the server's reasons when a call cannot start", () => {
    render(<ErrorBox error={new ApiError(409, "NOT_ELIGIBLE", "R001 cannot be called now",
      { reasons: [{ code: "DNC", message: "Retailer is on the do-not-call list" }] }, "cid-1")} />);
    expect(screen.getByRole("alert")).toHaveTextContent("NOT_ELIGIBLE: R001 cannot be called now");
    expect(screen.getByText("Retailer is on the do-not-call list")).toBeInTheDocument();
    expect(screen.getByText(/cid-1/)).toBeInTheDocument();
  });
  it("formats overview tiles by unit and shows missing values as a dash", () => {
    const base = { key: "k", label: "L", source: "prototype activity", definition: "d" };
    expect(tileValue({ ...base, value: "1096.00", unit: "INR" })).toBe("₹1,096.00");
    expect(tileValue({ ...base, value: 0.5, unit: "ratio" })).toBe("50.0%");
    expect(tileValue({ ...base, value: null, unit: "ratio" })).toBe("—");
    expect(tileValue({ ...base, value: 1200, unit: null })).toBe("1,200");
  });
});
