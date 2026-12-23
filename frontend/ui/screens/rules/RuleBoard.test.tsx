import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { AletheiaProvider } from "@/ui/kit";
import type { RuleScope } from "@/lib/api/v2/object";
import { RuleBoard, paceLine } from "./RuleBoard";

vi.mock("./gateQueries", () => ({
  useGateReviews: () => ({ items: [], open: 0, available: false, find: () => null, q: {} }),
  useGate: () => ({ items: [], open: 0, available: false, find: () => null, mode: "enforce", blocks: () => false }),
  useGateMode: () => ({ data: undefined }),
  useGateReview: () => ({ data: undefined }),
}));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const s = vi.hoisted(() => ({
  hist: {} as Record<string, unknown>,
  recs: {} as Record<string, unknown>,
  refetch: vi.fn(),
  decide: vi.fn(),
  acceptAll: vi.fn(),
}));
const ok = (data: unknown) => ({ isLoading: false, isError: false, data, refetch: s.refetch });

vi.mock("@/lib/v2/object-queries", () => ({
  useRuleHistory: () => s.hist,
  useRuleFailuresBy: () => ok({ groups: [] }),
  useConfigImpact: () => ok([]),
  useWorkGroups: () => ok([]),
  useStewards: () => ok([{ id: "u1", name: "Demo Steward", email: "steward@demo.test" }]),
}));
vi.mock("@/lib/v2/queries", () => ({ useObjectRules: () => ok([]), useReceipt: () => ok(undefined) }));
vi.mock("@/lib/api/next/failing", () => ({ RECORDS_PAGE: 50, useFailingRecords: () => s.recs }));
vi.mock("@/lib/api/work", () => ({ decide: s.decide, acceptAllInGroup: s.acceptAll, downloadFixSheet: vi.fn() }));
vi.mock("./queries", () => ({
  useRuleReads: () => ok(undefined),
  useAct: (fn: (a: unknown) => unknown) => ({ mutate: (a: unknown) => fn(a), isPending: false }),
}));

const runs = [
  { version_id: "r3", run_at: "2026-12-03T00:00:00Z", affected_count: 40, total_count: 1000, pass_rate: 0.96, module: "material_master", severity: "high", hit_rate: 0, suppressed: false },
  { version_id: "r2", run_at: "2026-12-02T00:00:00Z", affected_count: 70, total_count: 1000, pass_rate: 0.93, module: "material_master", severity: "high", hit_rate: 0, suppressed: false },
  { version_id: "r1", run_at: "2026-12-01T00:00:00Z", affected_count: 100, total_count: 1000, pass_rate: 0.9, module: "material_master", severity: "high", hit_rate: 0, suppressed: false },
];
const rec = (key: string, fix: string | null) => ({ record_key: key, field: "MTART", current_value: "", expected_value: fix });
const scope = (objects: unknown[] = [{ module: "material_master", run_id: "r3" }]) =>
  ({ check_id: "MM142", module: "material_master", definition: { message: "Material type is set", severity: "high", field: "MTART", params: {} }, objects, failing_records: 40, versions: [], tenant_rule: null }) as unknown as RuleScope;

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  s.decide.mockClear(); s.acceptAll.mockClear(); s.refetch.mockClear();
  s.hist = ok(runs);
  s.recs = ok({ items: [rec("M-1", "FERT"), rec("M-2", null)], total: 2 });
});
afterEach(() => undo());

const board = (sc = scope()) => render(<AletheiaProvider><RuleBoard id="MM142" scope={sc} /></AletheiaProvider>);

describe("RuleBoard", () => {
  it("shows the run tiles, the run chart and the pace", () => {
    board();
    expect(screen.getByText("Records failing in this run")).toBeTruthy();
    expect(screen.getByRole("img", { name: "Failing records in each of the last 3 runs" })).toBeTruthy();
    expect(screen.getByText(paceLine(runs) ?? "")).toBeTruthy();
  });

  it("applies the proposed fix of the selected record only", () => {
    board();
    expect((screen.getByRole("button", { name: "Apply 0 fixes" }) as HTMLButtonElement).title).toBe("No records on this page have a fix.");
    fireEvent.click(screen.getByLabelText("Select record M-1"));
    fireEvent.click(screen.getByLabelText("Select record M-2"));
    fireEvent.click(screen.getByRole("button", { name: "Apply 1 fixes" }));
    expect(s.decide).toHaveBeenCalledWith([{ module: "material_master", record_key: "M-1", check_id: "MM142", action: "accept" }], "r3");
  });

  it("assigns the selected records to the chosen steward", () => {
    board();
    fireEvent.click(screen.getByLabelText("Select record M-2"));
    const assign = screen.getByRole("button", { name: "Assign" }) as HTMLButtonElement;
    expect(assign.title).toBe("Choose a steward first.");
    fireEvent.change(screen.getByLabelText("Assign to"), { target: { value: "u1" } });
    fireEvent.click(assign);
    expect(s.decide).toHaveBeenCalledWith([{ module: "material_master", record_key: "M-2", check_id: "MM142", action: "assign", assignee: "u1" }], "r3");
  });

  it("says the rule has not run when there is no run", () => {
    s.hist = ok([]);
    board(scope([]));
    expect(screen.getAllByText("This rule has not run yet").length).toBeGreaterThan(0);
    expect(screen.queryByRole("toolbar", { name: "Bulk actions" })).toBeNull();
  });

  it("retries a failed history read", () => {
    s.hist = { isLoading: false, isError: true, data: undefined, refetch: s.refetch };
    board();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.refetch).toHaveBeenCalled();
  });
});
