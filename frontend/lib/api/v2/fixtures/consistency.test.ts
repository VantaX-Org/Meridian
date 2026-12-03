import { describe, expect, it } from "vitest";
import landscapeJson from "./landscape.json";
import { portfolioRead, stepFor } from "./portfolio";
import { fixtureRunsPage, FIXTURE_MODULE, FIXTURE_RUNS, FIXTURE_RUNS_2, FIXTURE_SYSTEM } from "@/lib/api/next/runs-fixture";

/** The demo data set must reconcile: a header count and the list it heads come from the same rows. */
describe("fixture counts reconcile", () => {
  const L = landscapeJson as unknown as { cells: { module: string; system_id: string; score: number | null }[]; sentence: { objects: number; held_under_85: number } };
  const page = portfolioRead("/objects/portfolio", { limit: 500 }) as { objects: { module: string; system_id: string; composite_score: number | null }[]; total: number };

  it("has one portfolio row per landscape cell", () => {
    expect(page.total).toBe(L.cells.length);
    expect(page.total).toBe(L.sentence.objects);
    expect(new Set(page.objects.map((o) => `${o.system_id}/${o.module}`)).size).toBe(page.total);
  });

  it("counts the same objects under 85 as the landscape sentence", () => {
    expect(page.objects.filter((o) => (o.composite_score ?? 0) < 85).length).toBe(L.sentence.held_under_85);
  });

  it("puts each object at the cycle step its score and freshness call for, not a cycled one", () => {
    expect([stepFor(null, false), stepFor(90, true), stepFor(60, false), stepFor(84.9, false), stepFor(85, false)]).toEqual(["pull", "pull", "clean", "clean", "compare"]);
    const rows = page.objects as unknown as { composite_score: number | null; freshness: string; step: string }[];
    for (const r of rows) expect(r.step).toBe(stepFor(r.composite_score, r.freshness === "stale"));
  });

  it("gives the runs ledger and the runs board one total for the same scope", () => {
    expect(fixtureRunsPage({ limit: 50 }).total).toBe(FIXTURE_RUNS + FIXTURE_RUNS_2);
    const board = fixtureRunsPage({ system_id: FIXTURE_SYSTEM, module: FIXTURE_MODULE, limit: 30 });
    expect(board.versions.length).toBe(30);
    expect(board.total).toBe(FIXTURE_RUNS);
  });
});
