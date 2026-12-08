import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderScreen } from "../test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { Move } from "./Move";
import { PLAN, route } from "./move-fixture";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/client", async (orig) => {
  const m = await orig<typeof import("@/lib/api/client")>();
  const mk = () => ({ get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() });
  return { ...m, default: mk(), uploadApiClient: mk() };
});

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); });
afterEach(() => undo());

describe("Move", () => {
  it("opens the plan step of the plan named in ?plan=, as the Load move plans list links it", async () => {
    window.history.replaceState(null, "", "/load/move?plan=p1");
    route({ "GET /api/v1/migration/move/plans/p1": PLAN });
    renderScreen(<Move />);
    expect(await screen.findByTestId("unplaced")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Check before loading" })).toBeTruthy();
  });
});
