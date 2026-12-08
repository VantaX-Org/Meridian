import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { getUrl } from "@/ui/testing/nav-store";
import { AletheiaProvider } from "@/ui/kit";
import { AnalyticsFusion } from "./AnalyticsFusion";
import { InsightsFusion } from "./InsightsFusion";
import { MonitorBoard } from "../MonitorBoard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const exportGrid = vi.fn<(b: unknown) => Promise<string>>(async () => "x.xlsx");
vi.mock("@/lib/api/v2/roles", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/roles")>()), exportGrid: (b: unknown) => exportGrid(b) }));

let undo: () => void = () => undefined;
const routes = () => exportGrid.mock.calls.map((c) => (c[0] as { route: string }).route);
beforeEach(() => { undo = stubLayout(); exportGrid.mockClear(); window.sessionStorage.clear(); });
afterEach(() => undo());

async function pressAll(min = 1): Promise<void> {
  await waitFor(() => expect(screen.getAllByRole("button", { name: /Export view/ }).length).toBeGreaterThanOrEqual(min), { timeout: 8000 });
  for (const b of screen.getAllByRole("button", { name: /Export view/ })) {
    fireEvent.click(b);
    fireEvent.click((await screen.findAllByRole("button", { name: /^Export \d+ rows$/ }))[0]);
  }
}

describe("insights exports and drills", () => {
  it("exports the insights cards and drills a cause cluster to the work queue", async () => {
    window.history.replaceState(null, "", "/insights?fixture=1");
    renderWithQuery(<AletheiaProvider><InsightsFusion /></AletheiaProvider>);
    await screen.findAllByText("Findings and causes", undefined, { timeout: 8000 });
    await pressAll();
    await waitFor(() => expect(routes()).toContain("insights-findings"));
    expect(routes().some((r) => r === "insights-cause-clusters" || r === "insights-value-at-risk")).toBe(true);
    const links = Array.from(document.querySelectorAll("a[href*='/work?module=']"));
    expect(links.length).toBeGreaterThan(0);
  });
  it("exports the analytics cards", async () => {
    window.history.replaceState(null, "", "/insights?fixture=1");
    renderWithQuery(<AletheiaProvider><AnalyticsFusion /></AletheiaProvider>);
    await screen.findByText("Rule effectiveness", undefined, { timeout: 8000 });
    await pressAll();
    await waitFor(() => expect(routes()).toContain("insights-score-by-dimension"));
  });
});

describe("monitor board series", () => {
  it("exports the per run series and drills a run bar to its run", async () => {
    window.history.replaceState(null, "", "/monitor?fixture=1");
    renderWithQuery(<AletheiaProvider><MonitorBoard /></AletheiaProvider>);
    await screen.findByTestId("monitor-board", undefined, { timeout: 5000 });
    await pressAll(2);
    await waitFor(() => expect(routes()).toContain("insights-new-findings-per-run"));
    const bar = await waitFor(() => { const b = screen.getByRole("region", { name: "New findings per run" }).querySelector("button.mx-hit"); if (!b) throw new Error("no bar"); return b as HTMLButtonElement; });
    fireEvent.click(bar);
    await waitFor(() => expect(getUrl()).toMatch(/\/run\//));
  });
});
