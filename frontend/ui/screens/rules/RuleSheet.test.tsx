import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { LibraryRuleSheet, RuleSheet } from "./RuleSheet";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const s = vi.hoisted(() => ({ scope: {} as Record<string, unknown>, lib: {} as Record<string, unknown>, mutate: vi.fn(), refetch: vi.fn() }));
vi.mock("@/lib/v2/object-queries", () => ({ useRuleScope: () => s.scope }));
vi.mock("./queries", () => ({ useRuleLibrary: () => s.lib, useAct: () => ({ mutate: s.mutate, isPending: false }) }));

const rule = { id: "MM142", check_id: "MM142", name: "MM142: Material type set", description: "Every material has a type.", severity: "high", module: "material_master", enabled: true, last_pass_rate: 0.9, last_affected_count: 12 };

beforeEach(() => { s.mutate.mockClear(); s.refetch.mockClear(); });

describe("RuleSheet", () => {
  it("shows the rule meaning, failing count and links into its page", () => {
    s.scope = { isError: false, data: { definition: { message: "Material type is set" }, authority: { why_it_matters: "Types drive the views." }, failing_records: 1200 }, refetch: s.refetch };
    renderWithQuery(<RuleSheet arg={{ id: "MM142" }} />);
    expect(screen.getByText("Types drive the views.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open the rule" }).getAttribute("href")).toContain("/r/MM142");
    expect(screen.getByRole("link", { name: "Open the fix tab" }).getAttribute("href")).toContain("tab=fix");
  });

  it("shows a skeleton until the rule is read", () => {
    s.scope = { isError: false, data: undefined, refetch: s.refetch };
    renderWithQuery(<RuleSheet arg={{ id: "MM142" }} />);
    expect(screen.queryByRole("link", { name: "Open the rule" })).toBeNull();
  });

  it("retries a failed read", () => {
    s.scope = { isError: true, data: undefined, refetch: s.refetch };
    renderWithQuery(<RuleSheet arg={{ id: "MM142" }} />);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.refetch).toHaveBeenCalled();
  });
});

describe("LibraryRuleSheet", () => {
  it("shows the library rule and switches it off", () => {
    s.lib = { isError: false, data: { rules: [rule] }, refetch: s.refetch };
    renderWithQuery(<LibraryRuleSheet arg={{ id: "MM142" }} />);
    expect(screen.getByText("Every material has a type.")).toBeTruthy();
    fireEvent.click(screen.getByRole("switch", { name: "Rule is on" }));
    expect(s.mutate).toHaveBeenCalledWith(false);
  });

  it("shows a skeleton when the rule is not in the library", () => {
    s.lib = { isError: false, data: { rules: [] }, refetch: s.refetch };
    renderWithQuery(<LibraryRuleSheet arg={{ id: "MM142" }} />);
    expect(screen.queryByRole("switch")).toBeNull();
  });

  it("retries a failed library read", () => {
    s.lib = { isError: true, data: undefined, refetch: s.refetch };
    renderWithQuery(<LibraryRuleSheet arg={{ id: "MM142" }} />);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.refetch).toHaveBeenCalled();
  });
});
