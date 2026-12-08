import type { CountryScore } from "@/lib/api/v2/runs";
import { currentTag, t } from "./i18n";

// ponytail: ISO 3 to 2 for the countries Komatsu runs in; Intl names 2-letter codes, others show the code alone.
const ISO2: Record<string, string> = { ZAF: "ZA", NAM: "NA", BWA: "BW", MOZ: "MZ", ZMB: "ZM", ZWE: "ZW", COD: "CD", GHA: "GH" };

/** The country's name in the interface language, from an ISO 2 or 3 code; the code itself when Intl has no name. */
export function countryName(code: string): string {
  if (code === "unknown") return t("No country");
  try { return new Intl.DisplayNames([currentTag()], { type: "region" }).of(ISO2[code] ?? code) ?? code; } catch { return code; }
}

/** "ZAF South Africa": the code with its name beside it; "No country" alone for unknown. */
export const countryLabel = (code: string): string => {
  const name = countryName(code);
  return code === "unknown" || name === code ? name : `${code} ${name}`;
};

/** by_country from the API as CountryGates rows; an older API that sent a map, or nothing, gives no rows. */
export function countryRows(data: CountryScore[] | null | undefined) {
  if (!Array.isArray(data)) return [];
  return data.map((c) => ({ code: c.country === "unknown" ? "?" : c.country, name: countryName(c.country), score: c.score, records: c.records, failing: c.failing_records }));
}

/** "4,200 records, 310 failing" under a country bar. */
export function countryNote(r: { records?: number | null; failing?: number | null }): string | null {
  if (r.records == null) return null;
  const n = r.records.toLocaleString(currentTag());
  return r.failing == null ? t("{n} records", { n }) : t("{n} records, {m} failing", { n, m: r.failing.toLocaleString(currentTag()) });
}
