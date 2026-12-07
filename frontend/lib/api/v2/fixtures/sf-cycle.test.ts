import { beforeEach, describe, expect, it } from "vitest";
import { fixtureResponse, fixtureWrite, resetWorkFixture } from "./index";
import { SF_MODULES, SF_RUN_ID } from "./work-fixture";
import { fixtureRun, fixtureRunsPage } from "@/lib/api/next/runs-fixture";
import { ruleModules } from "@/ui/screens/object-tabs/Records";
import type { Landscape, WorkPage } from "../types";
import type { WorkGroup, WorkSummary } from "@/lib/api/work";

const SF_SYSTEM = "a1b2c3d4-0003-4000-8000-000000000003";

beforeEach(() => resetWorkFixture());

describe("the SuccessFactors cycle in fixture mode", () => {
  it("the landscape carries all nine SuccessFactors objects, analysed, critical breaches never above the rules measured", () => {
    const l = fixtureResponse<Landscape>("/landscape", {});
    const sf = l.cells.filter((c) => SF_MODULES.includes(c.module));
    expect(sf.map((c) => c.module).sort()).toEqual([...SF_MODULES].sort());
    for (const c of sf) {
      expect(c.score).not.toBeNull();
      expect(c.breaches.length).toBeLessThanOrEqual(c.rules_measured ?? 0);
    }
    expect(l.systems.find((s) => s.id === SF_SYSTEM)?.latest_run_id).toBe(SF_RUN_ID);
  });

  it("the runs list and run head answer for the SuccessFactors run", () => {
    const page = fixtureRunsPage({ system_id: SF_SYSTEM, module: "compensation", limit: 20, offset: 0 });
    expect(page.versions.map((v) => v.id)).toEqual([SF_RUN_ID]);
    const head = fixtureRun(SF_RUN_ID);
    expect(Object.keys(head?.dqs_summary ?? {}).sort()).toEqual([...SF_MODULES].sort());
  });

  it("every SuccessFactors object has fix rows with field descriptions and labelled options", () => {
    for (const mod of SF_MODULES) {
      const p = fixtureResponse<WorkPage>("/work/records", { module: mod, limit: 50 });
      expect(p.items.length, mod).toBeGreaterThan(0);
      for (const r of p.items) {
        expect(r.field_description, `${mod} ${r.checks[0]}`).toBeTruthy();
        for (const v of r.possible_values ?? []) expect(v.label, `${mod} ${v.value}`).toBeTruthy();
      }
      const g = fixtureResponse<{ groups: WorkGroup[] }>("/work/groups", { module: mod }).groups;
      expect(g.length, mod).toBeGreaterThan(0);
      expect(g.every((x) => x.module === mod)).toBe(true);
    }
  });

  it("the unfiltered fix list stays material master's", () => {
    const p = fixtureResponse<WorkPage>("/work/records", { limit: 200 });
    expect(p.items.some((r) => SF_MODULES.includes(r.module))).toBe(false);
  });

  it("accepting a SuccessFactors group leaves the material master headline unchanged", () => {
    const before = fixtureResponse<WorkSummary>("/work/summary", {}).objects[0].statuses;
    const g = fixtureResponse<{ groups: WorkGroup[] }>("/work/groups", { module: "employee_central" }).groups[0];
    fixtureWrite("POST", `/work/groups/${g.check_id}/accept-all`, null, { module: "employee_central" });
    expect(fixtureResponse<WorkSummary>("/work/summary", {}).objects[0].statuses).toEqual(before);
  });
});

describe("ruleModules", () => {
  it("maps the rule id in the name to the rule's module, else the id without its prefix", () => {
    const m = ruleModules([
      { id: "rule-1", name: "MM142: Material type is set", module: "material_master" },
      { id: "rule-EC001", name: "Hire date is set", module: "employee_central" },
    ]);
    expect(m.get("MM142")).toBe("material_master");
    expect(m.get("EC001")).toBe("employee_central");
  });
});
