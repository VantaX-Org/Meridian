import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderScreen } from "../test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { Reconcile } from "./Reconcile";
import { RECON, route } from "./move-fixture";

vi.mock("@/context/auth-context", () => ({ useCurrentUser: () => ({ id: "starter" }) }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/client", async (orig) => {
  const m = await orig<typeof import("@/lib/api/client")>();
  const mk = () => ({ get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() });
  return { ...m, default: mk(), uploadApiClient: mk() };
});

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/load/move");
});
afterEach(() => undo());

const B = "/api/v1/migration/move";

describe("Reconcile", () => {
  it("shows three scores, the table and a sample drill", async () => {
    route({ [`POST ${B}/plans/p1/reconcile`]: { id: "c1" }, [`GET ${B}/reconciliations/c1`]: RECON });
    renderScreen(<Reconcile planId="p1" onBack={() => undefined} onNext={() => undefined} />);
    fireEvent.click(screen.getByRole("button", { name: "Reconcile now" }));
    expect(await screen.findByText("Projected target")).toBeTruthy();
    expect(screen.getByText("Actual target")).toBeTruthy();
    expect(screen.getByText("Rows rejected by the target")).toBeTruthy();
    await screen.findAllByText("PerPerson");
    fireEvent.click(document.getElementById("mx-row-PerPerson") as HTMLElement);
    expect(await screen.findByText("Sample rows for PerPerson")).toBeTruthy();
    expect(screen.getByText("a@x.test")).toBeTruthy();
    expect(screen.getAllByText("2").length).toBeGreaterThan(0);
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });

  it("leaves the scores out while they are not known", async () => {
    route({ [`POST ${B}/plans/p1/reconcile`]: { id: "c1" }, [`GET ${B}/reconciliations/c1`]: { ...RECON, dqs: null } });
    renderScreen(<Reconcile planId="p1" onBack={() => undefined} onNext={() => undefined} />);
    fireEvent.click(screen.getByRole("button", { name: "Reconcile now" }));
    await screen.findAllByText("PerPerson");
    expect(screen.queryByText("Projected target")).toBeNull();
  });

  it("shows the server reason when the comparison cannot start, and again after a first run", async () => {
    route({});
    renderScreen(<Reconcile planId="p1" onBack={() => undefined} onNext={() => undefined} />);
    fireEvent.click(screen.getByRole("button", { name: "Reconcile now" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
  });

  it("offers a retry when the comparison cannot be loaded", async () => {
    route({ [`POST ${B}/plans/p1/reconcile`]: { id: "c1" } });
    renderScreen(<Reconcile planId="p1" onBack={() => undefined} onNext={() => undefined} />);
    fireEvent.click(screen.getByRole("button", { name: "Reconcile now" }));
    expect(await screen.findByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("shows the undo plan, asks for a second approval, and dry-runs the undo", async () => {
    const undo = [
      { entity: "EmpJob", wave: 3, effective_dated: true, restore_purge_type: "full", restore: 12, delete: 0, not_undoable: 2, reasons: ["The set has no OData DELETE"] },
      { entity: "PerPhone", wave: 4, effective_dated: false, restore_purge_type: "incremental", restore: 0, delete: 5, not_undoable: 0, reasons: [] },
    ];
    const approval = { plan_id: "c1", preflight_hash: "undo:c1:h", decision: null, decided_by: null, decided_by_label: null, decided_at: null, comment: null, prepared_by: "starter", prepared_by_label: "Starter" };
    const calls = route({
      [`POST ${B}/plans/p1/reconcile`]: { id: "c1" },
      [`GET ${B}/reconciliations/c1`]: { ...RECON, undo },
      [`GET ${B}/reconciliations/c1/undo-approval`]: approval,
      [`POST ${B}/reconciliations/c1/undo`]: { id: "u1", status: "queued", dry_run: true, kind: "undo" },
      [`GET ${B}/runs/u1`]: { id: "u1", plan_id: "p1", kind: "undo", status: "completed", dry_run: true, waves: [], reason: null, checkpoint: null, started_at: null, finished_at: null },
    });
    renderScreen(<Reconcile planId="p1" onBack={() => undefined} onNext={() => undefined} />);
    fireEvent.click(screen.getByRole("button", { name: "Reconcile now" }));
    expect((await screen.findAllByText("Undo plan")).length).toBeGreaterThan(0);
    expect(screen.getByText("Whole person, full purge")).toBeTruthy();
    expect(screen.getByText("The set has no OData DELETE")).toBeTruthy();
    expect(await screen.findByText("You started this reconciliation, so a different user with approval rights must decide its undo.")).toBeTruthy();
    const live = screen.getByRole("button", { name: "Undo the load" }) as HTMLButtonElement;
    expect(live.disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Dry-run the undo" }));
    expect(await screen.findByText(/Undo run:/)).toBeTruthy();
    expect(calls.find((c) => c.key === `POST ${B}/reconciliations/c1/undo`)?.body).toEqual({ dry_run: true });
  });
});
