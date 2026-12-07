import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import { LoadDepth } from "./LoadDepth";

const m = vi.hoisted(() => ({ runs: [] as unknown[], decide: vi.fn() }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/v2/depth-d", () => ({
  getCycle: async () => ({ steps: ["pull", "export", "fix", "import", "rescore", "load"].map((step, i) => ({ step, state: i < 2 ? "done" : i === 2 ? "current" : "waiting", at: null })), current: "fix", to_fix: 10, fixed: 4 }),
}));
vi.mock("@/lib/api/v2/score", () => ({ getScoreHistory: async () => ({ history: [], modules: {} }) }));
vi.mock("@/lib/api/v2/migration", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/v2/migration")>()),
  getMigrationRuns: async () => ({ runs: m.runs }),
  getLoadEvents: async () => ({ items: [], total: 0, limit: 50, offset: 0, next_offset: null }),
  getLoadApproval: async () => ({ status: "none" }),
  decideLoad: m.decide,
}));
vi.mock("./hooks", async (orig) => ({ ...(await orig<typeof import("./hooks")>()), useLoadPlan: () => ({ data: { objects: [] } }), useRecon: () => ({ data: undefined }) }));

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/load?fixture=1"); m.runs = []; m.decide.mockReset(); });
afterEach(() => undo());

const view = () => renderWithQuery(<AletheiaProvider><LoadDepth /></AletheiaProvider>);

describe("load depth", () => {
  it("shows the six cycle steps and says why there are no load files without a run", async () => {
    view();
    expect(await screen.findByText("You are here")).toBeTruthy();
    expect(screen.getByText("Re-score")).toBeTruthy();
    expect(await screen.findAllByText("No finished run yet")).not.toHaveLength(0);
  });

  it("offers the dry-run report only for an S/4 dry run", async () => {
    m.runs = [{ id: "r1234567890", status: "complete", completed_at: "2026-12-01T00:00:00Z", mode: "extract", source_version_id: "v1" }];
    view();
    expect(await screen.findByText("The dry-run report exists only for an S/4 dry run.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Dry-run report/ }));
    expect((await screen.findByRole("button", { name: "Export" })).hasAttribute("disabled")).toBe(true);
  });
});
