import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { AnalyticsFusion } from "./AnalyticsFusion";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/work-analytics", async (orig) => ({
  ...(await orig<object>()),
  getRuleFeedback: vi.fn(async () => ({ rules: [{ check_id: "MM035", flagged: 0, real: 0, false_positive_rate: null }] })),
}));
vi.mock("@/lib/api/v2/insights", async (orig) => ({
  ...(await orig<object>()),
  getRuleRanking: vi.fn(async () => ({ rows: [{ check_id: "MM035", name: "Material description missing" }] })),
}));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/insights"); });
afterEach(() => undo());

describe("rule effectiveness with nothing flagged", () => {
  it("shows n/a, never a 0 percent real-problem rate", async () => {
    renderWithQuery(<AletheiaProvider><AnalyticsFusion /></AletheiaProvider>);
    const row = (await screen.findByText("MM035", undefined, { timeout: 8000 })).closest("tr")!;
    expect(row.textContent).not.toContain("0%");
    expect(row.textContent).toContain("n/a");
  });
});
