import { describe, expect, it } from "vitest";
import type { ObjectMonitor } from "@/lib/api/v2/run-ops";
import { monitorLanes } from "./monitorLanes";

const obj = (module: string, freshness: ObjectMonitor["freshness"], failing = 0, next: string | null = "2026-10-23T05:00:00Z"): ObjectMonitor => ({
  module, system_id: "ecc", last_run_at: "2026-10-16T05:00:00Z", last_version_id: "v1", trigger: "scheduled", requested_by_label: null,
  cadence: { cron: "0 5 * * 1", active: true, interval_seconds: 604_800, profile_id: "p" }, next_run_at: next, freshness,
  baseline: { kind: "previous", version_id: null, run_at: null },
  drift: { new_failing: 0, recovered: 0, newly_failing_rules: [], recovered_rules: [], newly_failing_rule_count: failing, recovered_rule_count: 2 },
});

describe("monitorLanes", () => {
  it("sorts objects into failed, stale, due, fresh and not scheduled", () => {
    const lanes = monitorLanes([obj("fi_gl", "paused"), obj("material_master", "fresh"), obj("accounts_receivable", "stale"), obj("hcm", "failed"), obj("asset_accounting", "manual"), obj("accounts_payable", "due")], (p) => p);
    expect(lanes.map((l) => l.id)).toEqual(["failed", "stale", "due", "fresh", "off"]);
    expect(lanes.map((l) => l.cards.length)).toEqual([1, 1, 1, 1, 2]);
    expect(lanes[4].cards.map((c) => c.badge?.label)).toEqual(["Paused", "Manual"]);
  });
  it("leads with newly failing rules, says when it runs next and links the object", () => {
    const [, , , fresh, off] = monitorLanes([obj("material_master", "fresh", 3), obj("asset_accounting", "manual", 0, null)], (p) => `${p}?fixture=1`);
    const c = fresh.cards[0];
    expect(c.code).toEqual({ code: "material_master" });
    expect(c.value).toMatchObject({ text: "3", band: "critical" });
    expect(c.facts?.[2]).toBe("Recovered: 2");
    expect(c.action?.href).toBe("/o/_/material-master?fixture=1");
    expect(off.cards[0].value?.band).toBe("target");
    expect(off.cards[0].facts?.[1]).toBe("Not scheduled");
  });
});
