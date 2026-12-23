import { t } from "@/lib/v2/i18n";
import type { AttrItem, AttrOutcome } from "@/lib/api/v2/attributes";
import { formatPct } from "@/lib/format";

export const outcomeText = (o: AttrOutcome): string =>
  o === "proposed" ? t("Ready to accept") : o === "review" ? t("To review") : o === "conflict" ? t("Disagrees with SAP") : o === "ambiguous" ? t("Two values found") : o === "unit_unknown" ? t("Unit not known") : t("Sample");
/** The confidence and where it comes from: a starting value, or the steward acceptance rate. */
export const confidenceText = (i: Pick<AttrItem, "confidence" | "confidence_basis" | "decisions">): string =>
  `${formatPct(i.confidence * 100)}, ${i.confidence_basis === "observed" ? (i.decisions ? t("observed over {n} decisions", { n: i.decisions }) : t("observed from steward decisions")) : t("starting value")}`;
export const valueText = (i: Pick<AttrItem, "value" | "unit">): string => (i.unit ? `${i.value} ${i.unit}` : i.value);
/** The source text of an item and the place to mark: the surrounding text when the API sent it, else the span alone. */
export function spanOf(i: Pick<AttrItem, "context_text" | "span_text" | "span_start" | "span_end">): { text: string; start: number; end: number } {
  if (i.context_text) return { text: i.context_text, start: i.span_start, end: i.span_end };
  const s = i.span_text ?? "";
  return { text: s, start: 0, end: s.length };
}
