import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { AletheiaProvider } from "@/ui/kit";
import { Rule } from "./Rule";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const s = vi.hoisted(() => ({ scope: {} as Record<string, unknown>, refetch: vi.fn() }));
vi.mock("@/lib/v2/object-queries", () => ({ useRuleScope: () => s.scope, useRuleHistory: () => ({ data: [] }) }));
vi.mock("./Advisory", () => ({ useAdvisorySet: () => new Set<string>(), AdvisoryChip: () => <span>Advisory</span> }));
vi.mock("./RulePrecisionCard", () => ({ AdvisoryBanner: () => null, RulePrecisionCard: () => null }));
vi.mock("./RuleBoard", () => ({ RuleBoard: () => <p>board</p> }));
vi.mock("./RuleFix", () => ({ RuleFix: () => <p>fix tab</p> }));
vi.mock("./RuleProve", () => ({ ProveTab: () => <p>prove tab</p> }));
vi.mock("./RuleTabs", () => ({ OverviewTab: () => <p>overview tab</p>, WhyTab: () => <p>why tab</p>, HistoryTab: () => <p>history tab</p> }));

const data = { check_id: "MM142", name: "Material type set", module: "material_master", definition: { severity: "high", message: "Material type is set" }, authority: {}, objects: [{ system_id: "s1", module: "material_master" }], failing_records: 3 };

beforeEach(() => { s.refetch.mockClear(); window.history.replaceState(null, "", "/r/MM142"); });

const page = () => render(<AletheiaProvider><Rule id="MM142" /></AletheiaProvider>);

describe("Rule", () => {
  it("shows the rule title, its clean cycle link and switches tabs", () => {
    s.scope = { isLoading: false, isError: false, data, refetch: s.refetch };
    page();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toContain("MM142 Material type set");
    expect(screen.getByRole("link", { name: "Open in clean cycle" }).getAttribute("href")).toContain("rule=MM142");
    expect(screen.getByText("overview tab")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Fix" }));
    expect(screen.getByText("fix tab")).toBeTruthy();
  });

  it("shows a skeleton while the rule loads", () => {
    s.scope = { isLoading: true, isError: false, data: undefined, refetch: s.refetch };
    page();
    expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
  });

  it("retries when the rule could not be loaded", () => {
    s.scope = { isLoading: false, isError: true, data: undefined, refetch: s.refetch };
    page();
    expect(screen.getByText("The rule could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.refetch).toHaveBeenCalled();
  });
});
