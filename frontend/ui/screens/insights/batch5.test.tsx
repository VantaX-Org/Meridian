import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { ReportsD } from "@/ui/screens/admin/ReportsD";
import { DimensionHeat, RuleEffect, Slices, ThroughputTrend } from "./AnalyticsD";
import { Briefing, ConfigImpact } from "./InsightsD";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/insights?fixture=1");
});
afterEach(() => undo());
const wrap = (n: React.ReactNode) => <AletheiaProvider>{n}</AletheiaProvider>;
const mid = String.fromCharCode(0xb7);

describe("batch 5 analytics blocks (fixture mode)", () => {
  it("dimension heatmap draws its rows", async () => {
    renderWithQuery(wrap(<DimensionHeat />));
    expect(await screen.findByRole("heading", { name: "Object by dimension" }, { timeout: 5000 })).toBeTruthy();
    expect((await screen.findAllByRole("row", {}, { timeout: 5000 })).length).toBeGreaterThan(1);
  });
  it("slices, rule effect and throughput render without a middle dot", async () => {
    const { container } = renderWithQuery(wrap(<><Slices /><RuleEffect /><ThroughputTrend /></>));
    expect(await screen.findByRole("heading", { name: "Rule effectiveness" }, { timeout: 5000 })).toBeTruthy();
    expect(await screen.findByRole("heading", { name: "Steward throughput" })).toBeTruthy();
    expect(container.textContent ?? "").not.toContain(mid);
  });
});

describe("batch 5 insights", () => {
  it("briefing states rules and records and links to the work queue", async () => {
    renderWithQuery(wrap(<Briefing />));
    expect(await screen.findByText(/rules fail on .* records\. Start with /, {}, { timeout: 5000 })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Fix the failing records" }).getAttribute("href")).toContain("/work");
  });
  it("target system features table shows blocking rules with text", async () => {
    renderWithQuery(wrap(<ConfigImpact />));
    expect(await screen.findByRole("heading", { name: "Target system features" }, { timeout: 5000 })).toBeTruthy();
  });
});

describe("batch 5 reports", () => {
  it("shows library, executive pack, share link and the existing sections", async () => {
    window.history.replaceState(null, "", "/reports?fixture=1");
    renderWithQuery(wrap(<ReportsD />));
    expect(await screen.findByRole("heading", { name: "Report library" }, { timeout: 5000 })).toBeTruthy();
    expect(await screen.findByRole("heading", { name: "Executive pack" })).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Create link" })).toBeTruthy();
    expect(await screen.findByRole("heading", { name: "Schedules" }, { timeout: 5000 })).toBeTruthy();
  });
});
