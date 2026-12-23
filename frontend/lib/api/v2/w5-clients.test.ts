import { beforeEach, describe, expect, it } from "vitest";
import { answerReview, getReview, getThresholds, listReviews, startReview } from "./rule-gate";
import { getAttrStatus, listAttrRuns } from "./attributes";
import { getRecordSummary, listRecordViolations } from "./record-contracts";
import { checkPack, getPackKeys, listLayers } from "./rule-packs";
import { resetWorkFixture } from "./fixtures";

beforeEach(() => { window.history.replaceState(null, "", "/rules?fixture=1"); resetWorkFixture(); });

describe("the Wave 5 clients on their fixtures", () => {
  it("gate: reviews list, an unknown one is 404, an answer is kept", async () => {
    expect((await listReviews()).items.length).toBeGreaterThan(0);
    await expect(getReview("gr-999")).rejects.toMatchObject({ response: { status: 404 } });
    const r = await getReview("gr-1");
    const s = r.samples[0];
    await answerReview("gr-1", [{ sample_id: s.id, verdict: "correct" }]);
    expect((await getReview("gr-1")).samples.find((x) => x.id === s.id)?.verdict).toBe("correct");
    expect(["off", "warn", "enforce"]).toContain((await getThresholds()).mode ?? "enforce");
    expect((await startReview("learned", "lp-001")).id).toBeTruthy();
  });
  it("attributes, record contracts and packs answer", async () => {
    expect((await getAttrStatus()).enabled).toBeDefined();
    expect((await listAttrRuns("material_master")).items.length).toBe(1);
    expect((await getRecordSummary("ct-1")).open).toBeGreaterThan(0);
    expect((await listRecordViolations("ct-1", {})).items.length).toBeGreaterThan(0);
    expect((await listLayers()).layers.length).toBeGreaterThan(0);
    expect((await getPackKeys()).trusted.length).toBeGreaterThan(0);
    expect(typeof checkPack).toBe("function");
  });
});
