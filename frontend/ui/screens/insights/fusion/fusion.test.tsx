import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { risers } from "./AnalyticsFusion";
import { AnalyticsFusion } from "./AnalyticsFusion";
import { InsightsFusion, topShare } from "./InsightsFusion";
import { ReportsFusion } from "./ReportsFusion";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const dl = vi.hoisted(() => ({ trend: vi.fn(async () => "t.pdf"), rules: vi.fn(async () => "r.pdf"), dict: vi.fn(async () => "d.pdf") }));
vi.mock("@/lib/api/v2/reports", async (orig) => ({ ...(await orig<object>()), downloadTrendReport: dl.trend, downloadRulesReport: dl.rules, downloadDictionaryReport: dl.dict }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/insights?fixture=1"); });
afterEach(() => undo());

describe("fusion helpers", () => {
  it("counts risers over objects with two scores", () => {
    const s = (id: string, values: (number | null)[]) => ({ id, label: id, values });
    expect(risers([s("a", [1, 2]), s("b", [3, 2]), s("c", [null, 5])])).toEqual({ up: 1, of: 2 });
  });
  it("sums the biggest causes", () => {
    expect(topShare([50, 30, 20], 2)).toEqual({ n: 2, pct: 80 });
    expect(topShare([])).toBeNull();
  });
});

describe("fusion screens in fixture mode", () => {
  it("renders insights", async () => {
    renderWithQuery(<AletheiaProvider><InsightsFusion /></AletheiaProvider>);
    expect((await screen.findAllByText("Findings and causes", undefined, { timeout: 8000 })).length).toBeGreaterThan(0);
  });
  it("renders analytics", async () => {
    renderWithQuery(<AletheiaProvider><AnalyticsFusion /></AletheiaProvider>);
    expect(await screen.findByText("Score by run", undefined, { timeout: 8000 })).toBeTruthy();
    expect(await screen.findByText("Rule effectiveness", undefined, { timeout: 8000 })).toBeTruthy();
  });
  it("renders reports", async () => {
    renderWithQuery(<AletheiaProvider><ReportsFusion /></AletheiaProvider>);
    expect((await screen.findAllByText("Reports", undefined, { timeout: 8000 })).length).toBeGreaterThan(0);
  });
  it("downloads the trend, rules and dictionary PDFs", async () => {
    renderWithQuery(<AletheiaProvider><ReportsFusion /></AletheiaProvider>);
    for (const [name, fn] of [["Trend PDF", dl.trend], ["Rules PDF", dl.rules], ["Dictionary PDF", dl.dict]] as const) {
      const btn = await screen.findByRole("button", { name }, { timeout: 8000 });
      expect(btn.getAttribute("title")).toMatch(/PDF/);
      await waitFor(() => expect((btn as HTMLButtonElement).disabled).toBe(false), { timeout: 8000 });
      fireEvent.click(btn);
      await waitFor(() => expect(fn).toHaveBeenCalled());
    }
  });
});
