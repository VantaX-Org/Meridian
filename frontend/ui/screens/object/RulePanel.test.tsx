import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { RulePanel } from "./RulePanel";
import type { RuleView } from "./RuleGrid";
import type { ObjectData } from "./useObjectData";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
afterEach(cleanup);

const mk = (id: string, over: Partial<RuleView> = {}): RuleView => ({
  check_id: id, name: `Rule ${id}`, field: "MATNR", field_description: "Material number", severity: "high", affected_count: 5, total_count: 100,
  pass_rate: 95, value_at_risk: null, dimension: "completeness", why: "Material numbers must be present.",
  state: "failing", cap: "no", proposal: "yes", backf: "no", dim: "completeness", propN: 3, backN: null, ...over,
} as RuleView);
const a = mk("R1"), b = mk("R2");
const d = { groups: [{ check_id: "R1", proposed: 3, open: 5 }] } as unknown as ObjectData;

const mount = (over: { rule?: RuleView; canAct?: boolean; onOpen?: (id: string) => void; onClose?: () => void } = {}) => {
  const props = { onOpen: vi.fn(), onClose: vi.fn(), ...over };
  render(<RulePanel rule={over.rule ?? a} siblings={[a, b]} d={d} side canAct={over.canAct ?? true}
    fixHref={(seg, r) => `/fix/${seg}/${r}`} ruleHref="/rules/R1" onOpen={props.onOpen} onClose={props.onClose} />);
  return props;
};
const tab = (name: RegExp) => fireEvent.click(screen.getByRole("tab", { name }));

describe("RulePanel", () => {
  it("shows the overview for the rule", () => {
    mount();
    expect(screen.getAllByText("Failing records").length).toBeGreaterThan(0);
    expect(screen.getByText("Pass rate")).toBeTruthy();
    expect(screen.getByText("of 100 checked")).toBeTruthy();
  });

  it("offers fix actions when the run is current", () => {
    mount();
    tab(/^Fix/);
    expect(screen.getByRole("link", { name: "Review fixes" }).getAttribute("href")).toBe("/fix/proposed/R1");
    expect(screen.getByRole("link", { name: "Assign records" }).getAttribute("href")).toBe("/fix/manual/R1");
  });

  it("turns actions off with a reason when the run is not current", () => {
    mount({ canAct: false });
    tab(/^Fix/);
    expect(screen.getByText(/not the current run, so actions are off/)).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Review fixes" })).toBeNull();
  });

  it("says when no work is open for the rule", () => {
    mount({ rule: b });
    tab(/^Fix/);
    expect(screen.getByText("No work is open for this rule yet.")).toBeTruthy();
  });

  it("explains why and links to the rule", () => {
    mount();
    tab(/^Why$/);
    expect(screen.getByText("Material numbers must be present.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open the rule" }).getAttribute("href")).toBe("/rules/R1");
  });

  it("steps to the next rule with J", () => {
    const p = mount();
    fireEvent.keyDown(screen.getByRole("region", { name: "Selected rule" }), { key: "j" });
    expect(p.onOpen).toHaveBeenCalledWith("R2");
  });
});
