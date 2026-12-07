import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderScreen } from "../test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { Plans } from "./Plans";
import { PLAN, route } from "./move-fixture";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/runs", async (orig) => ({
  ...(await orig<object>()),
  getSystemsExtended: async () => [{ id: "s1", name: "Dev ECC" }, { id: "s2", name: "New S4" }],
}));
vi.mock("@/lib/api/client", async (orig) => {
  const m = await orig<typeof import("@/lib/api/client")>();
  const mk = () => ({ get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() });
  return { ...m, default: mk(), uploadApiClient: mk() };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/load/move"); });
afterEach(() => undo());

describe("Plans", () => {
  it("lists plans already built with system names and opens one", async () => {
    route({ "GET /api/v1/migration/move/plans": [PLAN] });
    const onOpen = vi.fn();
    renderScreen(<Plans onOpen={onOpen} />);
    expect(await screen.findByText("Dev ECC")).toBeTruthy();
    expect(screen.getAllByText("Plans already built").length).toBeGreaterThan(0);
    expect(screen.getByText("New S4")).toBeTruthy();
    expect(screen.getByText("Cleansed")).toBeTruthy();
    expect(screen.getByText("Ready")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Open plan" }));
    expect(onOpen).toHaveBeenCalledWith("p1");
  });
  it("shows nothing when no plan was built", async () => {
    const calls = route({ "GET /api/v1/migration/move/plans": [] });
    renderScreen(<Plans onOpen={() => undefined} />);
    await vi.waitFor(() => expect(calls.length).toBeGreaterThan(0));
    await vi.waitFor(() => expect(screen.queryByText("Plans already built")).toBeNull());
  });
});
