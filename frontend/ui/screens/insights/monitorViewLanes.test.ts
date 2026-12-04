import { describe, expect, it, vi } from "vitest";
import type { BackAfterClean } from "@/lib/api/remediation";
import type { FieldShift } from "@/lib/api/v2/anomaly-rules";
import type { FirewallModuleRow } from "@/lib/api/v2/dq-firewall";
import type { LearnedBreak } from "@/lib/api/v2/learned-monitors";
import type { DriftAlert, ObjectContract } from "@/lib/api/v2/step9";
import { backLanes, contractLanes, driftLanes, gateLanes, learnedLanes, shiftLanes } from "./monitorViewLanes";

const ids = (lanes: { id: string; cards: { id: string }[] }[]) => lanes.map((l) => [l.id, l.cards.map((c) => c.id)]);

describe("monitorViewLanes", () => {
  it("backLanes: coming back now, came back before, held; code shows its message", () => {
    const rules = [
      { check_id: "MM-1", message: "Weight blank", fixed: 10, back: 0, back_recent: 0 },
      { check_id: "MM-2", message: "Unit wrong", fixed: 5, back: 3, back_recent: 1 },
      { check_id: "MM-3", message: null, fixed: 4, back: 2, back_recent: 0 },
    ] as unknown as BackAfterClean["rules"];
    const lanes = backLanes(rules);
    expect(ids(lanes)).toEqual([["recent", ["MM-2"]], ["before", ["MM-3"]], ["held", ["MM-1"]]]);
    expect(lanes[0].cards[0].code).toEqual({ code: "MM-2", description: "Unit wrong" });
    expect(lanes[0].cards[0].value?.band).toBe("critical");
  });

  it("learnedLanes: sorts by status and picking a card calls back", () => {
    const b = (id: string, status: string, severity = "high") =>
      ({ id, status, severity, module: "material_master", metric: "blank_rate", subject_code: "BRGEW", subject_description: "Gross weight", observed: 0.4, expected_low: 0, expected_high: 0.1, detected_at: "2026-12-01T00:00:00Z" }) as unknown as LearnedBreak;
    const pick = vi.fn();
    const lanes = learnedLanes([b("a", "open"), b("b", "snoozed"), b("c", "expected"), b("d", "below_minimum", "low")], pick, "b");
    expect(ids(lanes)).toEqual([["open", ["a"]], ["hand", ["b"]], ["expected", ["c", "d"]]]);
    expect(lanes[0].cards[0].code).toEqual({ code: "BRGEW", description: "Gross weight" });
    expect(lanes[1].cards[0].selected).toBe(true);
    lanes[0].cards[0].onSelect?.();
    expect(pick).toHaveBeenCalledWith(expect.objectContaining({ id: "a" }));
  });

  it("shiftLanes: severity lanes, field described", () => {
    const s = (id: string, severity: string) =>
      ({ id, severity, module: "material_master", field: "MEINS", field_description: "Base unit", kind: "null_spike", current: { blank_pct: 0.2 }, previous: { blank_pct: 0.01 }, detected_at: "2026-12-01T00:00:00Z" }) as unknown as FieldShift;
    const lanes = shiftLanes([s("1", "critical"), s("2", "medium"), s("3", "low"), s("4", "high")]);
    expect(ids(lanes)).toEqual([["high", ["1", "4"]], ["medium", ["2"]], ["low", ["3"]]]);
    expect(lanes[0].cards[0].code).toEqual({ code: "MEINS", description: "Base unit" });
  });

  it("driftLanes: rules affected first, queued rescore badged", () => {
    const a = (id: string, rules: string[], queued = false) =>
      ({ id, rules, rescore_queued: queued, system_name: "ECC", system_id: "ecc", areas: [{ area: "T001W", added: 1, removed: 0, changed: 2 }], created_at: "2026-12-01T00:00:00Z" }) as unknown as DriftAlert;
    const lanes = driftLanes([a("x", ["MM-1"], true), a("y", [])]);
    expect(ids(lanes)).toEqual([["rules", ["x"]], ["none", ["y"]]]);
    expect(lanes[0].cards[0].badge?.label).toBe("Queued");
    expect(lanes[0].cards[0].code?.code).toBe("T001W");
    expect(lanes[1].cards[0].badge).toBeUndefined();
  });

  it("contractLanes: enforced breach, reported breach, met", () => {
    const c = (contract_id: string, enforce: boolean, breaches: number) =>
      ({ contract_id, name: contract_id, producer: "material_master", consumer: "mm_purchasing", enforce, breaches: Array.from({ length: breaches }, () => ({ metric: "dqs", actual: 60, threshold: 70 })) }) as unknown as ObjectContract;
    const lanes = contractLanes([c("a", true, 1), c("b", false, 2), c("c", true, 0)]);
    expect(ids(lanes)).toEqual([["enforced", ["a"]], ["reported", ["b"]], ["met", ["c"]]]);
    expect(lanes[0].cards[0].value?.band).toBe("critical");
  });

  it("gateLanes: blocking objects sorted by blocked count", () => {
    const r = (module: string, blocked: number) => ({ module, blocked, checked: 100, passed: 100 - blocked }) as unknown as FirewallModuleRow;
    const lanes = gateLanes([r("fi_gl", 0), r("hcm", 2), r("material_master", 9)]);
    expect(ids(lanes)).toEqual([["blocking", ["material_master", "hcm"]], ["clear", ["fi_gl"]]]);
  });
});
