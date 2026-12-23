import { t } from "@/lib/v2/i18n";
import type { BadgeTone } from "@/ui/kit/Badge";
import { gateMode, PASSING, type GateMode, type GateReview, type GateStatus } from "@/lib/api/v2/rule-gate";

/** The short word of a review in a table cell: not started, {answered} of {n}, passed, on trial, not passed. */
export function gateWord(r: Pick<GateReview, "status" | "sample_size" | "open"> | null | undefined): string {
  if (!r) return t("Not started");
  switch (r.status) {
    case "sampling": return t("Drawing the sample");
    case "open": return t("{a} of {n}", { a: Math.max(0, r.sample_size - r.open), n: r.sample_size });
    case "passed": return t("Passed");
    case "provisional": return t("On trial");
    case "failed": return t("Not passed");
    case "grandfathered": return t("Active before sample reviews");
    case "revoked": return t("Revoked");
    default: return t("Sample could not be drawn");
  }
}
export const gateTone = (s: GateStatus | null | undefined): BadgeTone => (s === "passed" ? "go" : s === "provisional" || s === "grandfathered" || s === "open" || s === "sampling" ? "watch" : s === "failed" || s === "error" || s === "revoked" ? "stop" : "neutral");
/** Whether a rule with this review may be approved or published. */
export const gatePasses = (r: Pick<GateReview, "status"> | null | undefined): boolean => !!r && PASSING.includes(r.status);
/** The gate mode in the three words of the setting: enforce, advise, off. */
export const modeWord = (m: string | null | undefined): string => ({ enforce: t("enforce"), advise: t("advise"), off: t("off") } as Record<GateMode, string>)[gateMode(m)];
/** What the gate does in each mode, in one sentence. */
export const modeSentence = (m: string | null | undefined): string => (gateMode(m) === "enforce" ? t("Gate: enforce. A rule needs a passed sample review before it goes live.") : gateMode(m) === "advise" ? t("Gate: advise. Reviews are shown, and nothing is blocked.") : t("Gate: off. Rules go live without a sample review."));
export const TIP_REVIEW_FIRST = () => t("Review a sample of the records first");
