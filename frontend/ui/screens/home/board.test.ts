import { describe, expect, it } from "vitest";
import type { PortfolioRow } from "@/lib/api/next/portfolio";
import { boardCol, boardStatus, inZone, zoneCounts } from "./board";

const row = (o: Partial<PortfolioRow>): PortfolioRow => ({ module: "m", label: "M", version_id: "v", run_at: null, system_id: null, composite_score: null, raw_score: null, measured_score: null, capped: false, readiness: null, step: null, cycle: null, run_number: null, owner: null, trend: [], previous_score: null, new_issues: 0, regressed: 0, resolved: 0, freshness: null, ...o });
const cyc = (downloaded_at: string | null) => ({ number: 1, step: "clean" as const, since: null, parent_run: null, downloaded_at, downloaded_by: null });

describe("boardCol", () => {
  it("maps every cycle step to a column", () => {
    expect(boardCol(row({}))).toBe("pull");
    expect(boardCol(row({ step: "clean", cycle: cyc(null) }))).toBe("export");
    expect(boardCol(row({ step: "clean", cycle: cyc("2026-01-01") }))).toBe("fix");
    expect(boardCol(row({ step: "upload" }))).toBe("import");
    expect(boardCol(row({ step: "score" }))).toBe("rescore");
    expect(boardCol(row({ step: "compare", readiness: "warn" }))).toBe("rescore");
    expect(boardCol(row({ step: "compare", readiness: "pass" }))).toBe("load");
  });
  it("sets the status from the score", () => {
    expect(boardStatus({ composite_score: null })).toBe("none");
    expect(boardStatus({ composite_score: 84.9 })).toBe("held");
    expect(boardStatus({ composite_score: 85 })).toBe("ready");
  });
});

describe("zones", () => {
  const rows = [90, 85, 84, 70, 69, null].map((composite_score) => row({ composite_score }));
  it("boundaries: 85 is go, 70 is watch, 69 is stop; counts add up to all", () => {
    const c = zoneCounts(rows);
    expect(c).toEqual({ go: 2, watch: 2, stop: 1, none: 1, all: 6 });
    expect(c.go + c.watch + c.stop + c.none).toBe(c.all);
  });
  it("held means under 85 and scored-or-not; null zone keeps all", () => {
    expect(rows.filter((r) => inZone(r, "held")).length).toBe(3);
    expect(rows.filter((r) => inZone(r, null)).length).toBe(6);
  });
});
