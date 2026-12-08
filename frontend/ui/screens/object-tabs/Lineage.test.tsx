import { describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import type { RuleRow } from "@/lib/api/v2/types";
import { MODULE, fakeRun, q, renderTab } from "./testkit";
import { Lineage } from "./Lineage";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
const s = vi.hoisted(() => ({ rules: {} as Record<string, unknown> }));
vi.mock("@/lib/v2/queries", async (orig) => ({ ...(await orig<object>()), useObjectRules: () => s.rules }));
vi.mock("@/lib/v2/object-queries", async (orig) => ({ ...(await orig<object>()), useConfigImpact: () => ({ data: [] }) }));
vi.mock("./Blast", () => ({ BlastCard: () => <p>blast</p> }));
vi.mock("./Impact", () => ({ ImpactCard: () => <p>impact</p> }));

const rule = (check_id: string, field: string | null): RuleRow => ({ check_id, name: `Rule ${check_id}`, field, severity: "high", affected_count: 3, total_count: 100, pass_rate: 0.97, value_at_risk: null });

describe("Lineage tab", () => {
  it("draws table, field and rule columns from the rules", () => {
    s.rules = q([rule("MAT_001", "MARA.MATKL")]);
    renderTab(<Lineage o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByTestId("lead-lineage")).toBeTruthy();
    expect(screen.getAllByText("MARA").length).toBeGreaterThan(0);
    expect(screen.getByText("blast")).toBeTruthy();
  });

  it("says there is no lineage when no rule has a table field", () => {
    s.rules = q([rule("MAT_002", null)]);
    renderTab(<Lineage o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("No rule with a table field exists for this object, so there is no lineage to show.")).toBeTruthy();
  });

  it("shows loading, and an error whose retry refetches", () => {
    s.rules = q(undefined, { isLoading: true });
    const { unmount } = renderTab(<Lineage o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByLabelText("Loading lineage")).toBeTruthy();
    unmount();
    s.rules = q(undefined, { isError: true });
    renderTab(<Lineage o={fakeRun()} system="s1" module={MODULE} />);
    expect(screen.getByText("Lineage could not be loaded.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(s.rules.refetch).toHaveBeenCalled();
  });
});
