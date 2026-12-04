import { describe, expect, it } from "vitest";
import { workAnalyticsLanes } from "./workAnalyticsLanes";

const obj = (module: string, n: number, f: number, s: number) => ({
  module, new: n, fixed: f, still_failing: s, not_comparable_checks: 0,
  rules: { newly_failing: [], recovered: [], newly_failing_total: n ? 1 : 0, recovered_total: 0 },
});

describe("workAnalyticsLanes", () => {
  it("sorts objects into new failures, still failing and all fixed", () => {
    const lanes = workAnalyticsLanes([obj("fi_gl", 0, 4, 0), obj("material_master", 3, 1, 9), obj("customer_master", 0, 2, 5), obj("hcm", 1, 0, 20)], (p) => p);
    expect(lanes.map((l) => l.id)).toEqual(["new", "still", "clear"]);
    expect(lanes.map((l) => l.cards.map((c) => c.id))).toEqual([["hcm", "material_master"], ["customer_master"], ["fi_gl"]]);
  });
  it("shows the code with its text, what still fails and links the fixes", () => {
    const [n, s, c] = workAnalyticsLanes([obj("material_master", 3, 1, 9), obj("customer_master", 0, 2, 5), obj("fi_gl", 0, 4, 0)], (p) => `${p}?fixture=1`);
    expect(n.cards[0].code?.code).toBe("material_master");
    expect(n.cards[0].code?.description).toBeTruthy();
    expect(n.cards[0].value).toMatchObject({ text: "9", band: "critical" });
    expect(s.cards[0].value?.band).toBe("warning");
    expect(c.cards[0].value?.band).toBe("target");
    expect(n.cards[0].facts?.[0]).toBe("New: 3");
    expect(n.cards[0].action?.href).toBe("/o/_/material-master/fixes?fixture=1");
  });
});
