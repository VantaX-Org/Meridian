import { beforeEach, describe, expect, it } from "vitest";
import { getShadow, getShadowGroups, listLoadLogs } from "./shadow-load";
import { getReadiness, getStagePlan, putStagePlan } from "./readiness-forecast";
import { cycleOf, getSteps, seedSteps, simulate } from "./cutover";
import { buildPack, getPack, listKeys, listPacks, rotateKey, verifyPack } from "./evidence";
import { resetShadowFixture } from "./fixtures/shadow-load";
import { resetCutoverFixture } from "./fixtures/cutover";
import { resetEvidencePackFixture } from "./fixtures/evidence-pack";
import { resetReadinessFixture } from "./fixtures/readiness-forecast";

beforeEach(() => {
  window.history.replaceState(null, "", "/load?fixture=1");
  resetShadowFixture(); resetCutoverFixture(); resetEvidencePackFixture(); resetReadinessFixture();
});

describe("the programme clients on their fixtures", () => {
  it("shadow: a run has a prediction, another has none (404), logs list empty", async () => {
    expect((await getShadow("mig-0002")).records).toBeGreaterThan(0);
    await expect(getShadow("mig-9999")).rejects.toMatchObject({ response: { status: 404 } });
    expect((await getShadowGroups("mig-0002", { module: "business_partner" })).items.every((g) => g.module === "business_partner")).toBe(true);
    expect((await listLoadLogs("mig-0002")).items).toEqual([]);
  });

  it("readiness: a forecast per object, a stage plan that refuses an end before its start", async () => {
    const r = await getReadiness("w-2", "object");
    expect(r.items.some((i) => i.forecast?.status === "will_miss")).toBe(true);
    expect(r.items.every((i) => i.ref !== "")).toBe(true);
    const row = (await getStagePlan("w-2")).items[1];
    await expect(putStagePlan("w-2", "mock2", { planned_start: "2027-01-02T10:00:00Z", planned_end: "2027-01-01T10:00:00Z", posting_date: null, parallel_loads: 1, note: null })).rejects.toThrow();
    expect(row.stage).toBe("mock2");
  });

  it("cutover: seed once, simulate, and name a cycle", async () => {
    expect((await getSteps("w-2")).items).toEqual([]);
    expect((await seedSteps("w-2")).added).toBe(5);
    expect((await seedSteps("w-2")).added).toBe(0);
    expect((await simulate("w-2", { durations: { "cs-2": 60 } }, false)).duration_p50).toBeGreaterThan(0);
    expect(cycleOf({ response: { data: { cycle: ["a", "b", "a"] } } })).toEqual(["a", "b", "a"]);
    expect(cycleOf(new Error("x"))).toBeNull();
  });

  it("evidence: packs by run, a pack with its manifest, a verification and a rotation", async () => {
    expect((await listPacks({ run_id: "mig-0002" })).items.length).toBe(2);
    expect((await getPack("ep-1")).manifest.format).toBe("meridian-evidence/1");
    expect((await verifyPack("ep-1")).checks.map((c) => c.name)).toEqual(["manifest_hash", "signature", "audit_anchor", "ledger_head", "attachments", "files"]);
    expect((await buildPack("exp-0001")).job_id).toBeTruthy();
    const before = (await listKeys()).items.find((k) => k.active)?.fingerprint;
    const next = await rotateKey();
    expect(next.fingerprint).not.toBe(before);
    expect((await listKeys()).items.filter((k) => k.active).length).toBe(1);
  });
});
