import { describe, expect, it } from "vitest";
import type { LandscapeCell } from "@/lib/api/v2/types";
import { cleanLanes } from "./cleanLanes";

const cell = (module: string, system_id: string, score: number | null, records_checked: number, breaches: string[] = []): LandscapeCell => ({
  system_id, module, run_id: "r", score, raw_score: score, capped: breaches.length > 0, cap_level: breaches.length ? 70 : null, breaches,
  verdict: "go" as LandscapeCell["verdict"], coverage: 1, low_confidence: false, records_checked, rules_measured: 10, open_work: 0,
  dimensions: {} as LandscapeCell["dimensions"],
});

describe("cleanLanes", () => {
  const objects = [
    { module: "material_master", label: "Material master" }, { module: "fi_gl", label: "FI general ledger" },
    { module: "hcm", label: "HCM" }, { module: "project_system", label: "Project system" }, { module: "controlling", label: "Controlling" },
  ];
  const systems = [{ id: "ecc" }, { id: "s4" }];
  const cells = [
    cell("material_master", "ecc", 64, 61816, ["MM003", "MM035"]), cell("material_master", "s4", 99, 10),
    cell("fi_gl", "ecc", 93.4, 4216), cell("hcm", "ecc", 70, 5932, ["PA004"]), cell("project_system", "ecc", 85, 3584),
  ];

  it("sorts objects by the 70 and 85 gates, reading the system that holds most records", () => {
    const lanes = cleanLanes(objects, systems, cells, (p) => p);
    expect(lanes.map((l) => l.id)).toEqual(["under70", "gates", "over85", "none"]);
    expect(lanes.map((l) => l.cards.map((c) => c.id))).toEqual([["material_master"], ["hcm"], ["fi_gl", "project_system"], ["controlling"]]);
  });

  it("shows the score, the cap, the critical rules and links the object's fix tab", () => {
    const [under] = cleanLanes(objects, systems, cells, (p) => `${p}?fixture=1`);
    const c = under.cards[0];
    expect(c.value).toMatchObject({ band: "critical" });
    expect(c.badge?.label).toBe("Capped");
    expect(c.code).toEqual({ code: "material_master", description: "Material master" });
    expect(c.facts?.[0]).toBe("Critical rules over tolerance: 2");
    expect(c.action?.href).toBe("/o/_/material-master/fixes?fixture=1");
  });
});
