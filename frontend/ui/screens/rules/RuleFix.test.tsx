import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { RuleScope } from "@/lib/api/v2/object";
import { roleReason } from "@/lib/permissions";
import { RuleFix } from "./RuleFix";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const s = vi.hoisted(() => ({
  feedback: {} as Record<string, unknown>,
  refetch: vi.fn(),
  suppress: vi.fn(),
  toggle: vi.fn(),
  hand: vi.fn(),
  transition: vi.fn(),
  failed: [] as string[],
}));
const ok = (data: unknown) => ({ isLoading: false, isError: false, data, refetch: s.refetch });

vi.mock("@/lib/v2/object-queries", () => ({ useStewards: () => ok([{ id: "u1", name: "Demo Steward", email: "steward@demo.test" }]) }));
vi.mock("@/lib/api/v2/object", () => ({ suppressRule: s.suppress, handOffRule: s.hand }));
vi.mock("@/lib/api/v2/rulelib", () => ({ setRuleEnabled: s.toggle, endSuppression: vi.fn(), createRuleVersion: vi.fn(), transitionRuleVersion: s.transition }));
vi.mock("./queries", () => ({
  useFeedback: () => s.feedback,
  useSuppressions: () => ok({ suppressions: [] }),
  useTuning: () => ok({ proposals: [] }),
  useVersionDiff: () => ok(undefined),
  useAct: (fn: (a: unknown) => unknown) => ({ mutate: (a: unknown) => { void Promise.resolve(fn(a)).catch((e: Error) => { s.failed.push(e.message); }); }, isPending: false }),
}));

const scope = { check_id: "MM142", module: "material_master", definition: { params: {} }, objects: [], failing_records: 0, versions: [], tenant_rule: { id: "t1", enabled: true } } as unknown as RuleScope;

beforeEach(() => {
  window.history.replaceState(null, "", "/r/MM142?fixture=1");
  s.transition.mockReset(); s.failed.length = 0;
  s.suppress.mockClear(); s.toggle.mockClear(); s.hand.mockClear(); s.refetch.mockClear();
  s.feedback = ok({ rules: [{ check_id: "MM142", flagged: 10, false_positive: 2, real: 8, false_positive_rate: 0.2 }] });
});

describe("RuleFix", () => {
  it("shows the rule feedback and switches the rule off", () => {
    render(<RuleFix id="MM142" scope={scope} />);
    expect(screen.getByText("Flagged by people")).toBeTruthy();
    fireEvent.click(screen.getByRole("switch", { name: "Rule is on" }));
    expect(s.toggle).toHaveBeenCalledWith("t1", false);
  });

  it("suppresses the rule only once a reason is given", () => {
    render(<RuleFix id="MM142" scope={scope} />);
    const btn = screen.getByRole("button", { name: "Suppress the rule" }) as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    expect(btn.title).toBe("Enter a reason first.");
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Demo cleanup in progress" } });
    fireEvent.click(btn);
    expect(s.suppress).toHaveBeenCalledWith("MM142", "Demo cleanup in progress", expect.any(String));
  });

  it("hands the rule off to the chosen steward", () => {
    render(<RuleFix id="MM142" scope={scope} />);
    fireEvent.change(screen.getByLabelText("Steward"), { target: { value: "u1" } });
    fireEvent.click(screen.getByRole("button", { name: "Hand off" }));
    expect(s.hand).toHaveBeenCalledWith(expect.objectContaining({ check_id: "MM142", assignee_id: "u1" }));
  });

  it("shows empty states with no feedback, tuning or versions", () => {
    s.feedback = ok({ rules: [] });
    render(<RuleFix id="MM142" scope={{ ...scope, tenant_rule: null }} />);
    expect(screen.getByText("Nobody has given feedback on this rule yet.")).toBeTruthy();
    expect(screen.getByText("No tuning is proposed for this rule.")).toBeTruthy();
    expect(screen.getByText("No versions yet")).toBeTruthy();
    expect(screen.getByText("This rule is not in your library yet.")).toBeTruthy();
  });

  it("retries a failed secondary read", () => {
    s.feedback = { isLoading: false, isError: true, data: undefined, refetch: s.refetch };
    render(<RuleFix id="MM142" scope={scope} />);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.refetch).toHaveBeenCalled();
  });

  it("gives the role reason when a viewer cannot draft a version", () => {
    window.history.replaceState(null, "", "/r/MM142?fixture=1&role=viewer");
    render(<RuleFix id="MM142" scope={scope} />);
    expect((screen.getByRole("button", { name: "Draft the version" }) as HTMLButtonElement).title).toBe(roleReason("manage_rules"));
  });

  it("keeps a rule in draft and says why when its saved tests changed", async () => {
    const tests = [{ id: "a" }, { id: "b" }];
    s.transition.mockRejectedValueOnce({ response: { status: 409, data: { detail: "rule_tests_changed", tests } } });
    const draft = { ...scope, versions: [{ version: 3, state: "draft", author: "Demo", note: "tuned" }] } as unknown as RuleScope;
    render(<RuleFix id="MM142" scope={draft} />);
    fireEvent.click(screen.getByRole("button", { name: "Move to in_review" }));
    const msg = "2 saved tests give a different answer with this version. Re-answer them, then run again.";
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain(msg));
    expect(s.failed).toEqual([msg]);
    // The version was not moved: it is still a draft and can be sent again.
    expect(screen.getByText("Version 3, draft")).toBeTruthy();
    expect(s.transition).toHaveBeenCalledWith("t1", 3, "in_review");
    s.transition.mockResolvedValueOnce({});
    fireEvent.click(screen.getByRole("button", { name: "Run the tests again" }));
    await waitFor(() => expect(s.transition).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });
});
