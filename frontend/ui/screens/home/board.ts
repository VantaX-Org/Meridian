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
