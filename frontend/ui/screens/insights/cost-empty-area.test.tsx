import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { InsightsScreen } from "./InsightsScreen";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/insights", async (orig) => ({
  ...(await orig<object>()),
  getProvenCost: vi.fn(async () => ({
    currency: "ZAR",
    rows: [{ metric: "a", label: "Blocked invoices", amount: 1000, currency: "ZAR", by_currency: null, documents: 4, check_ids: [], l1: "Procure to pay" }],
    cost_by_l1: [{ l1: "Procure to pay", amount: 1000 }, { l1: "Order to cash", amount: 500 }],
    value_at_risk_by_l1: [],
  })),
}));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/insights"); });
afterEach(() => undo());

describe("Cost view with an area that has no rows", () => {
  it("shows only the empty state, not an empty table", async () => {
    renderWithQuery(<AletheiaProvider><InsightsScreen set="money" /></AletheiaProvider>);
    fireEvent.click(await screen.findByRole("tab", { name: "Proven cost" }));
    expect(await screen.findByText("Blocked invoices")).toBeTruthy();
    const area = within(await screen.findByLabelText("Cost by area"));
    fireEvent.click(area.getByText("Order to cash"));
    expect(await screen.findByText("No measure in this area")).toBeTruthy();
    expect(screen.queryByText("Blocked invoices")).toBeNull();
    expect(screen.queryByRole("table", { name: /proven cost/i })).toBeNull();
  });
});
