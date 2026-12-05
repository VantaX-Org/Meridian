import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { FIXTURE_TODAY } from "./index";
import landscapeJson from "./landscape.json";
import sfJson from "./sf-landscape.json";
import { portfolioRead, stepFor } from "./portfolio";
import { boardCol } from "@/ui/screens/home/board";
import { fixtureRunsPage, FIXTURE_MODULE, FIXTURE_RUNS, FIXTURE_RUNS_2, FIXTURE_SYSTEM } from "@/lib/api/next/runs-fixture";

/** The demo data set must reconcile: a header count and the list it heads come from the same rows. */
describe("fixture counts reconcile", () => {
  const L = landscapeJson as unknown as { cells: { module: string; system_id: string; score: number | null }[] };
  const SF = (sfJson as unknown as { cells: { score: number | null }[] }).cells;
  const ALL = [...L.cells, ...SF];
  const page = portfolioRead("/objects/portfolio", { limit: 500 }) as { objects: { module: string; system_id: string; composite_score: number | null }[]; total: number };

  it("has one portfolio row per landscape cell", () => {
    expect(page.total).toBe(ALL.length);
    expect(new Set(page.objects.map((o) => `${o.system_id}/${o.module}`)).size).toBe(page.total);
  });

  it("counts the same objects under 85 as the landscape sentence", () => {
    expect(page.objects.filter((o) => (o.composite_score ?? 0) < 85).length).toBe(ALL.filter((c) => (c.score ?? 0) < 85).length);
  });

  it("maps score and freshness to a cycle step", () => {
    expect([stepFor(null, false), stepFor(90, true), stepFor(60, false), stepFor(84.9, false), stepFor(85, false)]).toEqual(["pull", "pull", "clean", "clean", "compare"]);
  });

  it("fills all six Home board columns", () => {
    const cols = new Set(page.objects.map((o) => boardCol(o as never)));
    expect([...cols].sort()).toEqual(["export", "fix", "import", "load", "pull", "rescore"]);
  });

  it("dates nothing on the Load and Monitor screens after the fixture clock", () => {
    const end = `${FIXTURE_TODAY}T23:59:59Z`;
    for (const f of ["migration", "compare", "step9", "b8"]) {
      const stamps = readFileSync(`lib/api/v2/fixtures/${f}.ts`, "utf8").match(/2026-\d\d-\d\dT\d\d:\d\d:\d\dZ/g) ?? [];
      expect(stamps.filter((d) => d > end), f).toEqual([]);
    }
    const rows = page.objects as unknown as { run_at: string | null; cycle?: { since: string; downloaded_at: string | null } }[];
    for (const r of rows) for (const d of [r.run_at, r.cycle?.since, r.cycle?.downloaded_at]) if (d) expect(d <= end).toBe(true);
  });

  it("gives the runs ledger and the runs board one total for the same scope", () => {
    expect(fixtureRunsPage({ limit: 50 }).total).toBe(FIXTURE_RUNS + FIXTURE_RUNS_2);
    const board = fixtureRunsPage({ system_id: FIXTURE_SYSTEM, module: FIXTURE_MODULE, limit: 30 });
    expect(board.versions.length).toBe(30);
    expect(board.total).toBe(FIXTURE_RUNS);
  });
});
