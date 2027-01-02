import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import { DraftsView, FixDraftsView, PacksView } from "./RulesViews";

vi.mock("./gateQueries", () => ({
  useGateReviews: () => ({ items: [], open: 0, available: false, find: () => null, q: {} }),
  useGate: () => ({ items: [], open: 0, available: false, find: () => null, mode: "enforce", blocks: () => false }),
  useGateMode: () => ({ data: undefined }),
  useGateReview: () => ({ data: undefined }),
}));
vi.mock("./RuleW5Cards", () => ({ RuleLayersCard: () => null, RuleTestsCard: () => null, OverridesCard: () => null, LayerEntrySheet: () => null }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const s = vi.hoisted(() => ({ drafts: {} as Record<string, unknown>, packs: {} as Record<string, unknown>, fixes: {} as Record<string, unknown>, refetch: vi.fn(), publish: vi.fn(), apply: vi.fn(), approve: vi.fn(), many: vi.fn(), bulk: vi.fn(), cov: { modules: [] } as unknown, run: { status: "none", use_llm: false, modules: [] } as unknown }));
const ok = (data: unknown) => ({ isLoading: false, isError: false, data, refetch: s.refetch });
const failed = () => ({ isLoading: false, isError: true, data: undefined, refetch: s.refetch });

vi.mock("@/lib/api/v2/object", () => ({ approveLearned: vi.fn(), dryRunDraft: vi.fn(), mineFixes: vi.fn(), publishDraft: s.publish, rejectLearned: vi.fn() }));
vi.mock("@/lib/api/v2/step10", () => ({ applyPolicyPack: s.apply, clearPolicyGate: vi.fn(), setPolicyGate: vi.fn(), unapplyPolicyPack: vi.fn() }));
vi.mock("@/lib/api/v2/fix-drafts", () => ({ approveFix: s.approve, rejectFix: vi.fn(), approveFixes: s.many, startFixBulk: s.bulk }));
vi.mock("./PackEvidence", () => ({ PackEvidence: () => null }));
vi.mock("./DraftReview", () => ({ DraftReview: () => null }));
vi.mock("./queries", () => ({
  useAllDrafts: () => s.drafts,
  usePacks: () => s.packs,
  useFixDrafts: () => s.fixes,
  useFixCoverage: () => ok(s.cov),
  useFixBulk: () => ok(s.run),
  useFixQuality: () => ok({ modules: [], min_n: 0 }),
  useRuleNames: () => ({}),
  useAct: (fn: (a: unknown) => unknown) => ({ mutate: (a: unknown) => fn(a), isPending: false }),
}));

const draft = { id: "d1", domain: "dq_rule:material_master", proposed_rule: { id: "MM900", message: "Weight unit set", field: "GEWEI", severity: "medium" }, rationale: null };
const pack = { id: "p1", name: "Demo pack", authority: "Demo policy", description: "Demo classes.", applied: false, classes: [], coverage: { fields_classified: 1, rules_measured: 1, rules_evidencing: 1, failing_records: 0, classes_breached: 0 } };
const fix = { rule_id: "MM142", rule_text: "Material type set", field: "MTART", module: "material_master", status: "pending", confidence: "high", source: "derived", kind: "snap_check_table", basis: { kind: "snap_check_table", object: "MARA.MTART", target: "T134.MTART" }, steps: [{ op: "snap_source" }], verification: { failing: 40, fixed: 38, rejected: 0, still_failing: 2, touched_passing: 0, broken: 0 } };

let undo: () => void = () => undefined;
beforeEach(() => {
  undo = stubLayout();
  window.history.replaceState(null, "", "/rules?fixture=1");
  s.refetch.mockClear(); s.publish.mockClear(); s.apply.mockClear(); s.approve.mockClear();
  s.drafts = ok([draft]);
  s.packs = ok({ packs: [pack] });
  s.fixes = ok({ drafts: [fix] });
});
afterEach(() => undo());

describe("DraftsView", () => {
  it("publishes a draft rule", () => {
    render(<DraftsView />);
    fireEvent.click(screen.getByRole("button", { name: "Publish" }));
    expect(s.publish).toHaveBeenCalledWith("d1");
  });

  it("offers to write a rule when there are no drafts", () => {
    s.drafts = ok([]);
    render(<DraftsView />);
    expect(screen.getByText("No draft rules")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Write a rule" }).getAttribute("href")).toContain("/rules/dry-run");
  });

  it("retries a failed read", () => {
    s.drafts = failed();
    render(<DraftsView />);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.refetch).toHaveBeenCalled();
  });
});

describe("PacksView", () => {
  it("applies a pack", () => {
    render(<PacksView />);
    expect(screen.getByText("Demo classes.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Apply the pack" }));
    expect(s.apply).toHaveBeenCalledWith("p1");
  });

  it("says when there are no packs", () => {
    s.packs = ok({ packs: [] });
    render(<PacksView />);
    expect(screen.getByText("No policy packs")).toBeTruthy();
  });

  it("retries a failed read", () => {
    s.packs = failed();
    render(<PacksView />);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.refetch).toHaveBeenCalled();
  });
});

describe("FixDraftsView", () => {
  it("approves a fix draft", () => {
    render(<FixDraftsView fixture />);
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(s.approve).toHaveBeenCalledWith("MM142");
  });

  it("shows how each fix was found, where its values come from and its verification", () => {
    render(<FixDraftsView fixture />);
    expect(screen.getByText("Snap to the check table")).toBeTruthy();
    expect(screen.getByText("T134.MTART")).toBeTruthy();
    expect(screen.getByText("38 of 40 fixed, 0 broken")).toBeTruthy();
    expect(screen.getByText("Waiting for a second person")).toBeTruthy();
  });

  it("shows coverage by kind and the reason the rest has none", () => {
    s.cov = { modules: [{ module: "material_master", rules: 100, with_fix: 40, explicit: 10, implicit: 30, derived: 5, executable: 45, by_kind: {}, no_fix: { blank_needs_person: 30, multi_value: 2 } }] };
    render(<FixDraftsView fixture />);
    expect(screen.getAllByText("45%").length).toBe(2); // the total tile and the object row
    expect(screen.getByText("No machine fix: a blank value must come from a person. (30)")).toBeTruthy();
    s.cov = { modules: [] };
  });

  it("starts a bulk drafting run and reports the last one", () => {
    s.run = { status: "done", use_llm: false, modules: [{ module: "material_master", failing: 9, drafted: 4, instructions: 1, decided: 2, none: {} }] };
    render(<FixDraftsView fixture />);
    expect(screen.getByText(/9 failing rules and checks: 4 verified drafts, 1 instructions, 2 already decided/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Draft fixes" }));
    expect(s.bulk).toHaveBeenCalled();
    s.run = { status: "none", use_llm: false, modules: [] };
  });

  it("holds the bulk button while a run is under way", () => {
    s.run = { status: "queued", use_llm: false, modules: [] };
    render(<FixDraftsView fixture />);
    expect((screen.getByRole("button", { name: "Draft fixes" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("Drafting is under way.")).toBeTruthy();
    s.run = { status: "none", use_llm: false, modules: [] };
  });

  it("says when there are no fix drafts", () => {
    s.fixes = ok({ drafts: [] });
    render(<FixDraftsView fixture />);
    expect(screen.getByText("No fix drafts")).toBeTruthy();
  });

  it("retries a failed read", () => {
    s.fixes = failed();
    render(<FixDraftsView fixture />);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.refetch).toHaveBeenCalled();
  });
});
