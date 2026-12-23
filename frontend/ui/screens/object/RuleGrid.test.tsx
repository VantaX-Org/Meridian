import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { GridApi } from "@/ui/kit/useGridState";
import { ActiveFilters, buildRules, dimLabel, RuleGrid, sevLabel, visibleRules, type RuleView } from "./RuleGrid";
import type { ObjectData } from "./useObjectData";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("../rules/Advisory", () => ({ useAdvisorySet: () => new Set<string>(["R2"]), AdvisoryChip: () => <span>Advisory</span> }));
afterEach(cleanup);

const rule = (check_id: string, over: Partial<RuleView> = {}) => ({
  check_id, name: `MAT: Rule ${check_id}`, field: "MATNR", severity: "high", affected_count: 5, total_count: 100, pass_rate: 95,
  value_at_risk: 1200, dimension: "completeness", ...over,
});
const d = {
  all: [rule("R1"), rule("R2", { affected_count: 0, severity: "low", pass_rate: 100 })],
  groups: [{ check_id: "R1", proposed: 3, open: 5 }],
  capIds: ["R2"],
} as unknown as ObjectData;
const grid = (over: Partial<GridApi> = {}): GridApi =>
  ({ sort: null, filters: {}, groupBy: null, open: null, setSort: vi.fn(), setFilter: vi.fn(), clearFilters: vi.fn(), setGroupBy: vi.fn(), setOpen: vi.fn(), ...over }) as GridApi;

describe("buildRules", () => {
  it("derives state, cap, proposal and back-after-clean", () => {
    const rows = buildRules(d, { rules: [{ check_id: "R1", back: 2 }] } as never);
    expect(rows.map((r) => [r.state, r.cap, r.proposal, r.backf, r.propN, r.backN])).toEqual([
      ["failing", "no", "yes", "yes", 3, 2],
      ["passing", "yes", "no", "no", 0, 0],
    ]);
  });
  it("leaves proposal and back counts null when the data is absent", () => {
    const rows = buildRules({ ...d, groups: [] } as unknown as ObjectData, undefined);
    expect(rows[0].propN).toBeNull();
    expect(rows[0].backN).toBeNull();
  });
  it("labels severity and dimension", () => {
    expect(sevLabel("critical")).toBe("Critical");
    expect(sevLabel("x")).toBe("Info");
    expect(dimLabel("nope")).toBe("No dimension");
  });
});

describe("visibleRules", () => {
  it("keeps only rows that match the URL filters", () => {
    const rows = buildRules(d, undefined);
    expect(visibleRules(rows, grid()).length).toBe(2);
    expect(visibleRules(rows, grid({ filters: { severity: ["low"] } })).map((r) => r.check_id)).toEqual(["R2"]);
    expect(visibleRules(rows, grid({ filters: { state: ["failing"], cap: ["no"] } })).map((r) => r.check_id)).toEqual(["R1"]);
  });
});

describe("ActiveFilters", () => {
  it("says No filters when none are set", () => {
    render(<ActiveFilters grid={grid()} labelFor={(c, v) => `${c} ${v}`} />);
    expect(screen.getByText("No filters")).toBeTruthy();
  });
  it("removes one chip and clears all", () => {
    const g = grid({ filters: { severity: ["high", "low"] } });
    render(<ActiveFilters grid={g} labelFor={(_c, v) => v} />);
    fireEvent.click(screen.getByRole("button", { name: "Remove filter high" }));
    expect(g.setFilter).toHaveBeenCalledWith("severity", ["low"]);
    fireEvent.click(screen.getByRole("button", { name: "Clear all" }));
    expect(g.clearFilters).toHaveBeenCalled();
  });
});

describe("RuleGrid", () => {
  it("renders every rule with the library link and optional columns", () => {
    render(<RuleGrid rows={buildRules(d, undefined)} grid={grid()} currency="ZAR" href={(p) => `/x${p}`} hasProposal hasBack={false} />);
    expect(screen.getByText("Rule R1")).toBeTruthy();
    expect(screen.getByText("Rule R2")).toBeTruthy();
    expect(screen.getByText("With proposal")).toBeTruthy();
    expect(screen.queryByText("Back after clean")).toBeNull();
    expect(screen.getByText("ZAR at risk")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open the rule library" }).getAttribute("href")).toBe("/x/rules");
  });
});
