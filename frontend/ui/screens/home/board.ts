import type { PortfolioRow } from "@/lib/api/next/portfolio";
import { actionOf } from "@/lib/api/next/portfolio";

export type BoardCol = "pull" | "export" | "fix" | "import" | "rescore" | "load";
export const BOARD_COLS: BoardCol[] = ["pull", "export", "fix", "import", "rescore", "load"];

/**
 * The Flowboard column of one object. The API has no six-step field, so it is derived from the portfolio row only
 * (GET /objects/portfolio: `step`, `cycle.downloaded_at`, `readiness`):
 *   no run or step pull       -> pull
 *   step clean, no workbook   -> export   (cycle.downloaded_at is null)
 *   step clean, workbook out  -> fix      (downloaded, being fixed in Excel)
 *   step upload               -> import
 *   step score                -> rescore
 *   step compare, readiness pass (actionOf = ready) -> load
 *   step compare, otherwise   -> rescore  (compared, not yet ready: review the new score)
 */
export function boardCol(row: PortfolioRow): BoardCol {
  const a = actionOf(row);
  if (a === "ready") return "load";
  if (a === "clean") return row.cycle?.downloaded_at ? "fix" : "export";
  if (a === "upload") return "import";
  if (a === "score" || a === "compare") return "rescore";
  return "pull";
}

export type BoardStatus = "ready" | "held" | "none";
/** Ready at 85 or more, held under 85, none when never scored. */
export const boardStatus = (r: Pick<PortfolioRow, "composite_score">): BoardStatus =>
  r.composite_score === null ? "none" : r.composite_score >= 85 ? "ready" : "held";

/** Zone filter of the Objects list and the Home KPI links: go 85+, watch 70 to 85, stop under 70, held under 85, none not scored. */
export type Zone = "go" | "watch" | "stop" | "held" | "none";
export const ZONES: Exclude<Zone, "held">[] = ["go", "watch", "stop", "none"];
export const inZone = (r: Pick<PortfolioRow, "composite_score">, z: Zone | null): boolean => {
  const s = r.composite_score;
  if (z === null) return true;
  if (z === "none") return s === null;
  if (s === null) return false;
  return z === "go" ? s >= 85 : z === "watch" ? s >= 70 && s < 85 : z === "stop" ? s < 70 : s < 85;
};
/** One count per zone from the portfolio rows, so every screen shows the same numbers. */
export const zoneCounts = (rows: Pick<PortfolioRow, "composite_score">[]) => ({
  go: rows.filter((r) => inZone(r, "go")).length, watch: rows.filter((r) => inZone(r, "watch")).length,
  stop: rows.filter((r) => inZone(r, "stop")).length, none: rows.filter((r) => inZone(r, "none")).length, all: rows.length,
});
