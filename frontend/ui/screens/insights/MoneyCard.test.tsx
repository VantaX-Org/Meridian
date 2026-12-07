import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import * as s9 from "@/lib/api/v2/step9";
import { MoneyCard } from "./MoneyCard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/context/auth-context", () => ({ useAuth: () => ({ user: null, role: "viewer", can: () => false, logout: () => undefined }) }));
vi.mock("@/lib/api/v2/step9", async (orig) => ({ ...(await orig<typeof s9>()), getMoney: vi.fn() }));

let undo: () => void = () => undefined;
beforeEach(async () => {
  undo = stubLayout(); window.sessionStorage.clear(); window.history.replaceState(null, "", "/x?fixture=1");
  const real = await vi.importActual<typeof s9>("@/lib/api/v2/step9");
  vi.mocked(s9.getMoney).mockReset().mockImplementation(real.getMoney);
});
afterEach(() => undo());

describe("cost of waiting", () => {
  it("shows the cost tiles and blocked features", async () => {
    renderWithQuery(<MoneyCard />);
    expect((await screen.findAllByText("Cost per month", undefined, { timeout: 5000 })).length).toBeGreaterThan(0);
    expect(screen.getByRole("table", { name: "Blocked features and their cost" })).toBeTruthy();
    expect(vi.mocked(s9.getMoney)).toHaveBeenCalledWith("landscape", null);
  });

  it("empty says so", async () => {
    vi.mocked(s9.getMoney).mockResolvedValue({ scope: "landscape", id: null, as_of: "2026-12-01", currency: null, cost_model: false, features: [], totals: { opportunity_cost_per_month: null, cumulative_cost: null, features_blocked: 0, features_degraded: 0 }, ranking: { waves: [], objects: [] } });
    renderWithQuery(<MoneyCard />);
    expect(await screen.findByText("No blocked features", undefined, { timeout: 5000 })).toBeTruthy();
  });

  it("error offers retry", async () => {
    vi.mocked(s9.getMoney).mockRejectedValue(new Error("boom"));
    renderWithQuery(<MoneyCard />);
    expect(await screen.findByRole("button", { name: /Try again/ }, { timeout: 5000 })).toBeTruthy();
  });
});
