import { describe, expect, it } from "vitest";
import type { PortfolioRow } from "@/lib/api/next/portfolio";
import { boardCol, boardStatus } from "./board";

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
