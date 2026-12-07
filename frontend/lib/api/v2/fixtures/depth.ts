/**
 * Depth fixture: the three /depth views shaped like api/routes/depth.py. Plants and countries are those of the ECC
 * production material fixture; the paired run has a projected score and no actual, as before a load.
 */
import type { CountryStack, PairedRun, RuleHeatmap } from "@/lib/api/next/depth";

export const NONE_DEPTH = Symbol("not a depth path");

const RULES: [string, string, string, string, number[]][] = [
  ["MARA_BASE_UOM_BLANK", "high", "MEINS", "Base unit of measure is blank", [62, 31, 18]],
  ["MARC_MRP_TYPE_MISSING", "high", "DISMM", "MRP type missing", [40, 55, 12]],
  ["MARA_DESC_DUPLICATE", "medium", "MAKTX", "Duplicate material description", [28, 9, 22]],
  ["MARC_PLANT_STATUS", "low", "MMSTA", "Plant-specific status not set", [3, 14, 6]],
];
const PLANTS: [string, string][] = [["1000", "Johannesburg"], ["2000", "Durban"], ["3000", "Gaborone"]];

const heat = (by: "plant" | "country", runId: string): RuleHeatmap => {
  const cols = by === "plant" ? PLANTS : [["ZA", "South Africa"], ["BW", "Botswana"], ["NA", "Namibia"]];
  return {
    by, run_id: runId, sampled: false, truncated: false,
    columns: cols.map(([key, label], i) => ({ key, label, records: RULES.reduce((s, r) => s + r[4][i], 0) })),
    rows: RULES.map(([check_id, severity, field, , v]) => {
      const top = v.indexOf(Math.max(...v));
      return { check_id, severity, field, failing: v.reduce((a, b) => a + b, 0), worst: { key: cols[top][0], records: v[top] }, cells: Object.fromEntries(cols.map(([k], i) => [k, v[i]])) };
    }),
    reason: null,
  };
};

export function depthRead(path: string, params: Record<string, string | number | boolean | undefined>): unknown {
  const m = /^\/depth\/([^/]+)\/(rule-heatmap|country-stack|paired)$/.exec(path);
  if (!m) return NONE_DEPTH;
  const run = String(params.run_id ?? "");
  if (m[2] === "rule-heatmap") return heat(params.by === "country" ? "country" : "plant", run);
  if (m[2] === "country-stack") {
    const s: CountryStack = { countries: [{ country: "South Africa", auto: 96, manual: 44 }, { country: "Botswana", auto: 41, manual: 68 }, { country: "Namibia", auto: 27, manual: 31 }], auto: 164, manual: 143, sampled: false, reason: null };
    return s;
  }
  const p: PairedRun = {
    comparison_id: "cmp-1", source: 61.4, projected: 78.2, actual: null,
    actual_reason: "S/4 has not been loaded yet, so there is no measured score on the target.", projected_reason: null,
    reasons: [{ check_id: "MARA_BASE_UOM_BLANK", source_pass: 0.82, target_pass: 0.97 }],
    waterfall: [{ kind: "total", label: "Source", value: 61.4 }, { kind: "delta", label: "Mapping", value: 4.1 }, { kind: "total", label: "Projected", value: 78.2 }],
    plants: PLANTS.map(([plant, label], i) => ({ plant, label, dimensions: { Completeness: 40 - i * 9, Validity: 22 + i * 4, Uniqueness: 12 - i * 3 }, total: 74 + i * 2 })),
    reason: null,
  };
  return p;
}
