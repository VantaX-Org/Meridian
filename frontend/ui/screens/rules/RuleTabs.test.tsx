import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import type { RuleScope } from "@/lib/api/v2/object";
import { HistoryTab, OverviewTab, WhyTab } from "./RuleTabs";

const s = vi.hoisted(() => ({ hist: {} as Record<string, unknown>, reads: {} as Record<string, unknown>, refetch: vi.fn(), exp: vi.fn() }));
vi.mock("./gateQueries", () => ({
  useGateReviews: () => ({ items: [], open: 0, available: false, find: () => null, q: {} }),
  useGate: () => ({ items: [], open: 0, available: false, find: () => null, mode: "enforce", blocks: () => false }),
  useGateMode: () => ({ data: undefined }),
  useGateReview: () => ({ data: undefined }),
}));
vi.mock("./RuleW5Cards", () => ({ RuleLayersCard: () => null, RuleTestsCard: () => null, OverridesCard: () => null, LayerEntrySheet: () => null }));
vi.mock("@/lib/v2/object-queries", () => ({ useRuleHistory: () => s.hist, useRuleFailuresBy: () => ({ data: { groups: [] } }) }));
vi.mock("./RulePrecisionCard", () => ({ RulePrecisionCard: () => <p>precision card</p> }));
vi.mock("./queries", () => ({ useRuleReads: () => s.reads }));
vi.mock("@/lib/api/v2/setup-d", () => ({ exportRuleHistory: s.exp }));

const scope = (objects: unknown[]) => ({
  check_id: "MM142", module: "material_master",
  definition: { severity: "high", message: "Material type is set", field: "MTART", params: {} },
  authority: { why_it_matters: "Types drive the views." },
  objects, systems: [], contracts: [], failing_records: 3,
}) as unknown as RuleScope;

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); s.refetch.mockClear(); s.exp.mockClear(); });
afterEach(() => undo());

describe("OverviewTab", () => {
  it("shows the rule message and where it fails", () => {
    render(<OverviewTab id="MM142" scope={scope([{ system_id: "s1", module: "material_master", label: "Material", system_name: "Demo ECC", failing: 3 }])} />);
    expect(screen.getByText("Material type is set")).toBeTruthy();
    expect(screen.getByText("Material, Demo ECC")).toBeTruthy();
  });

  it("says when the rule fails nowhere", () => {
    render(<OverviewTab id="MM142" scope={scope([])} />);
    expect(screen.getByText("This rule fails nowhere")).toBeTruthy();
  });
});

describe("WhyTab", () => {
  it("shows why it matters and what the rule reads", () => {
    s.reads = { isLoading: false, data: { fields: ["MTART"], tables: ["MARA"], glossary_terms: [], owners: [] } };
    render(<WhyTab id="MM142" scope={scope([])} />);
    expect(screen.getByText("Types drive the views.")).toBeTruthy();
    expect(screen.getByText("Tables: MARA")).toBeTruthy();
  });

  it("says when lineage is not available", () => {
    s.reads = { isLoading: false, data: undefined };
    render(<WhyTab id="MM142" scope={scope([])} />);
    expect(screen.getByText("Lineage is not available for this rule.")).toBeTruthy();
    expect(screen.getByText("No split of the failures is available.")).toBeTruthy();
  });
});

describe("HistoryTab", () => {
  it("lists the runs and downloads them as CSV", () => {
    s.hist = { isLoading: false, isError: false, data: [{ version_id: "r1", run_at: "2026-12-01T00:00:00Z", affected_count: 3, total_count: 100, pass_rate: 0.97, suppressed: false }], refetch: s.refetch };
    render(<HistoryTab id="MM142" />);
    expect(screen.getByRole("group", { name: "Rule runs" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "CSV" }));
    expect(s.exp).toHaveBeenCalledWith("MM142", "csv");
  });

  it("says when the rule has not run", () => {
    s.hist = { isLoading: false, isError: false, data: [], refetch: s.refetch };
    render(<HistoryTab id="MM142" />);
    expect(screen.getByText("This rule has not run yet")).toBeTruthy();
  });

  it("retries a failed history read", () => {
    s.hist = { isLoading: false, isError: true, data: undefined, refetch: s.refetch };
    render(<HistoryTab id="MM142" />);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.refetch).toHaveBeenCalled();
  });
});
