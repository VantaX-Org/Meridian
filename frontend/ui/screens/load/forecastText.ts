import { t } from "@/lib/v2/i18n";
import type { BadgeTone } from "@/ui/kit/Badge";
import type { ForecastStatus, OpenClass, Stage } from "@/lib/api/v2/readiness-forecast";

export const stageName = (s: string | null | undefined): string => (s === "mock1" ? t("Mock load 1") : s === "mock2" ? t("Mock load 2") : s === "dress" ? t("Dress rehearsal") : s === "cutover" ? t("Cutover") : s === "plan" ? t("Plan") : "");
export const STAGE_LIST: Stage[] = ["mock1", "mock2", "dress", "cutover"];

export const statusText = (s: ForecastStatus, stage?: string | null): string =>
  s === "ready" ? t("Ready") : s === "on_track" ? t("On track") : s === "at_risk" ? t("At risk")
  : s === "will_miss" ? (stage ? t("Will miss {stage}", { stage: stageName(stage) }) : t("Will miss the next mock"))
  : s === "not_converging" ? t("More work is arriving than is being closed") : s === "no_history" ? t("No history") : t("No deadline");

export const statusTone = (s: ForecastStatus): BadgeTone => (s === "ready" || s === "on_track" ? "go" : s === "at_risk" ? "watch" : s === "will_miss" || s === "not_converging" ? "stop" : s === "no_deadline" ? "info" : "neutral");

export const className = (c: OpenClass): string => (c === "rule" ? t("Open rule results") : c === "decision" ? t("Open decisions") : t("Predicted load errors"));

/** The organisational unit of a row; "(client)" is the sentinel for a table with no unit of its own. */
export const unitText = (u: string | null | undefined): string => (!u || u === "(client)" ? t("Whole client") : u);
