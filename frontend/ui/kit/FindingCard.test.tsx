import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FindingCard } from "./FindingCard";

describe("FindingCard", () => {
  it("shows severity, id, what fails, reach, the filled facts and the keys, and drops an empty fact", () => {
    render(<FindingCard id="CVI-CUST-BP" sev="critical" sevLabel="Critical" title="A customer with no partner"
      reach="3 of 40 rows fail" flag={<span>Blocks the load</span>}
      facts={[{ label: "Why it matters", value: "CVI rejects it." }, { label: "Fix", value: "" }, { label: "Source", value: "SAP Note 2265093" }]}
      keys={{ label: "Failing keys", shown: ["C-1", "C-2"], more: "and 1 more" }} />);
    const card = screen.getByRole("article", { name: "CVI-CUST-BP A customer with no partner" });
    expect(card.querySelector("[data-sev='critical']")?.textContent).toBe("Critical");
    expect(screen.getByText("3 of 40 rows fail")).toBeTruthy();
    expect(screen.getByText("CVI rejects it.")).toBeTruthy();
    expect(screen.queryByText("Fix")).toBeNull();
    expect(screen.getByText("C-1, C-2")).toBeTruthy();
    expect(screen.getByText("and 1 more")).toBeTruthy();
  });
});

describe("FindingCard intelligence", () => {
  const base = { id: "R1", sev: "high" as const, sevLabel: "High", title: "A rule" };
  it("reads each part and marks the unknown ones", () => {
    render(<FindingCard {...base} intel={{ state: "ready", label: "What Meridian knows", rows: [
      { label: "Root cause", value: "82% set by an interface" }, { label: "Predicted load", value: "No shadow load yet.", unknown: true }] }} />);
    const sec = screen.getByRole("region", { name: "What Meridian knows" });
    expect(sec.textContent).toContain("82% set by an interface");
    expect(screen.getByText("No shadow load yet.").closest("[data-unknown]")).toBeTruthy();
    expect(screen.getByText("82% set by an interface").closest("[data-unknown]")).toBeNull();
  });
  it("shows loading, then an error with a retry", () => {
    const { rerender } = render(<FindingCard {...base} intel={{ state: "loading", label: "Intel", loadingLabel: "Reading" }} />);
    expect(screen.getByRole("status").textContent).toBe("Reading");
    let n = 0;
    rerender(<FindingCard {...base} intel={{ state: "error", label: "Intel", errorLabel: "Could not read.", retry: { label: "Try again", onRetry: () => { n += 1; } } }} />);
    expect(screen.getByRole("alert").textContent).toContain("Could not read.");
    screen.getByRole("button", { name: "Try again" }).click();
    expect(n).toBe(1);
  });
  it("draws nothing extra without intel", () => {
    render(<FindingCard {...base} />);
    expect(screen.queryByRole("region")).toBeNull();
  });
});
