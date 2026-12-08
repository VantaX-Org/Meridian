import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { stubLayout } from "@/ui/testing/layout-stub";
import type { RuleRow } from "@/lib/api/v2/types";
import { MODULE, fakeRun, q, renderTab } from "./testkit";
import { Rules } from "./Rules";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ rules: {} as Record<string, unknown> }));
vi.mock("@/lib/v2/queries", async (orig) => ({ ...(await orig<object>()), useObjectRules: () => s.rules }));

const rule = (check_id: string, affected_count: number): RuleRow => ({ check_id, name: `Rule ${check_id}`, field: "MARA.MATKL", severity: "high", affected_count, total_count: 100, pass_rate: 1 - affected_count / 100, value_at_risk: null });

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); });
afterEach(() => undo());

describe("Rules tab", () => {
  it("lists the rules, leads with pass and fail, and searches", () => {
    s.rules = q([rule("MAT_001", 12), rule("MAT_002", 0)]);
    renderTab(<Rules o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByTestId("lead-rules")).toBeTruthy();
    expect(screen.getByText("1 of 2 rules fail on at least one record.")).toBeTruthy();
    fireEvent.change(screen.getAllByLabelText("Search rules")[0], { target: { value: "zzz" } });
    expect(screen.getByText("No rule matches.")).toBeTruthy();
  });

  it("says no rule matches when none ran", () => {
    s.rules = q([]);
    renderTab(<Rules o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("No rule matches.")).toBeTruthy();
  });

  it("shows loading, and an error whose retry refetches", () => {
    s.rules = q(undefined, { isLoading: true });
    const { unmount } = renderTab(<Rules o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByLabelText("Loading rules")).toBeTruthy();
    unmount();
    s.rules = q(undefined, { isError: true });
    renderTab(<Rules o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("The rules could not be loaded.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.rules.refetch).toHaveBeenCalled();
  });
});
