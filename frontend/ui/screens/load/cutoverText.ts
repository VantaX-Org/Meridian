import { t } from "@/lib/v2/i18n";
import type { StepKind, Verdict } from "@/lib/api/v2/cutover";
import type { BadgeTone } from "@/ui/kit/Badge";

/** Seconds as hours and minutes, "Not rehearsed" when there is no figure. */
export const span = (s: number | null | undefined): string => {
  if (s === null || s === undefined) return t("Not rehearsed");
  const a = Math.abs(Math.round(s));
  const h = Math.floor(a / 3600), m = Math.round((a % 3600) / 60);
  const txt = h ? t("{h} h {m} min", { h, m }) : t("{m} min", { m });
  return s < 0 ? `-${txt}` : txt;
};
export const verdictText = (v: Verdict): string => (v === "fits" ? t("Fits") : v === "tight" ? t("Tight") : v === "over" ? t("Over") : v === "no_window" ? t("No window planned") : t("Incomplete"));
export const verdictTone = (v: Verdict): BadgeTone => (v === "fits" ? "go" : v === "tight" ? "watch" : v === "over" ? "stop" : v === "no_window" ? "info" : "neutral");
export const kindText = (k: StepKind): string => (k === "extract" ? t("Extract") : k === "check" ? t("Check") : k === "fix" ? t("Fix") : k === "analyse" ? t("Analyse") : k === "export" ? t("Export") : k === "load" ? t("Load") : k === "reconcile" ? t("Reconcile") : t("Manual"));
