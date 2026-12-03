import type { VersionHead } from "@/lib/api/v2/runs";
import { formatDate } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { statusOf, type StatusTone } from "@/lib/v2/status-vocab";
import { f1 } from "@/lib/v2/score";
import { CYCLE_STEPS, type CycleStepId } from "@/ui/kit/CycleStepper";

export const runPath = (id: string) => `/run/${id}`;

/** The name a person knows a run by: its label, else its number. */
export function runTitle(h: Pick<VersionHead, "label" | "run_number" | "id">): string {
  return h.label?.trim() || (h.run_number != null ? t("Run {n}", { n: h.run_number }) : h.id.slice(0, 8));
}

/** The objects a run scored, from its score summary, else its recorded modules. */
export function modulesOf(h: VersionHead): string[] {
  const k = Object.keys(h.dqs_summary ?? {});
  return k.length ? k : (h.metadata?.modules ?? []);
}

/** The run's overall score: the mean of the shown score of every object it scored. Null when it scored none. */
export function runScore(h: VersionHead): number | null {
  const v = Object.values(h.dqs_summary ?? {}).map((s) => s.composite_score ?? s.raw_score).filter((x): x is number => typeof x === "number");
  return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
}

export const scoreText = (n: number | null): string => (n === null ? t("n/a") : f1(n).replace(/[.,]0$/, ""));

/** How the run came about. */
export function sourceLabel(h: VersionHead): string {
  const m = h.metadata;
  if (m?.upload_id || m?.source === "upload") return t("Cleaned file uploaded");
  if (m?.source === "extraction" || m?.source === "pull") return t("Pulled from SAP");
  return m?.trigger === "scheduled" ? t("Scheduled") : t("Analysis");
}

export function statusLabel(s: string): string {
  switch (s) {
    case "complete": case "completed": return t("Complete");
    case "failed": return t("Failed");
    case "running": case "analysing": case "active": return t("Running");
    case "queued": case "pending": return t("Queued");
    case "cancelled": return t("Cancelled");
    case "agents_complete": case "analysed": case "scored": return t("Scored");
    case "agents_running": case "extracting": return t("Running");
    case "agents_failed": return t("Agents failed");
    case "extracted": case "profiled": return t("Extracted, not scored");
    default: return s.replace(/_/g, " ");
  }
}

/** Run states the backend names its own way, read through the one status vocabulary. */
const RUN_ALIAS: Record<string, string> = { complete: "completed", agents_complete: "completed", analysed: "completed", scored: "completed", agents_failed: "failed", analysing: "running", agents_running: "running", extracting: "running", extracted: "pending", profiled: "pending" };
export const statusTone = (s: string): StatusTone => statusOf(RUN_ALIAS[s] ?? s).tone;

export const when = (iso: string | number | null | undefined) => formatDate(iso, "datetime");

export const isLive = (s: string) => ["running", "analysing", "active", "queued", "pending", "agents_running", "extracting"].includes(s);

/** While the run is still working it cannot be past re-scoring, whatever the cycle record says. */
export const liveStep = (step: CycleStepId | null, live: boolean): CycleStepId | null =>
  live && step && CYCLE_STEPS.indexOf(step) > CYCLE_STEPS.indexOf("score") ? "score" : step;
