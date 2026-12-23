import { v2Locale } from "./format";

/**
 * Stored document amounts, one per currency, written as the documents hold them. Nothing is converted and nothing is added
 * across currencies. Returns null when the kind has no amount (count only), so the caller shows the count and no figure.
 */
export function amountsText(by: Record<string, number> | null | undefined): string | null {
  const entries = Object.entries(by ?? {});
  if (!entries.length) return null;
  const f = new Intl.NumberFormat(v2Locale(), { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return entries.sort(([a], [b]) => a.localeCompare(b)).map(([cur, v]) => `${cur} ${f.format(v)}`).join("; ");
}
