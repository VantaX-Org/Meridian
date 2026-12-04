import { describe, expect, it } from "vitest";
import type { WorkGroup } from "@/lib/api/v2/work";
import { ruleLanes } from "./ruleLanes";

const g = (check_id: string, severity: WorkGroup["severity"], records: number, more: Partial<WorkGroup> = {}): WorkGroup => ({
  check_id, module: "material_master", severity, dimension: null, message: `Rule ${check_id}`, field: "BRGEW", records, population: 1000,
  proposed: 2, truncated: false, statuses: {}, open: records, ...more,
});

describe("ruleLanes", () => {
  const groups = [g("MM001", "high", 10), g("MM002", "critical", 5), g("MM003", "high", 40), g("MM004", "low", 1, { field: null, population: null })];

  it("puts each rule in its severity lane, most records first", () => {
    const lanes = ruleLanes(groups, null, () => {}, new Map());
    expect(lanes.map((l) => l.id)).toEqual(["critical", "high", "medium", "low"]);
    expect(lanes.map((l) => l.cards.map((c) => c.id))).toEqual([["MM002"], ["MM003", "MM001"], [], ["MM004"]]);
  });

  it("names the rule with its text, the field with its text, share and decided count", () => {
    const lanes = ruleLanes(groups, "MM003", () => {}, new Map([["MM003", 4]]));
    const c = lanes[1].cards[0];
    expect(c.title).toBe("MM003, Rule MM003");
    expect(c.code?.code).toBe("BRGEW");
    expect(c.value?.text).toBe("40");
    expect(c.value?.band).toBe("warning");
    expect(c.badge?.label).toContain("4");
    expect(c.facts?.[0]).toContain("4.0");
    expect(c.selected).toBe(true);
    expect(lanes[3].cards[0].code).toBeUndefined();
    expect(lanes[3].cards[0].facts).toHaveLength(1);
  });

  it("picks a rule and unpicks it on the second press", () => {
    const seen: (string | null)[] = [];
    ruleLanes(groups, null, (id) => seen.push(id), new Map())[0].cards[0].onSelect?.();
    ruleLanes(groups, "MM002", (id) => seen.push(id), new Map())[0].cards[0].onSelect?.();
    expect(seen).toEqual(["MM002", null]);
  });
});
