/**
 * Fixture for GET /objects/portfolio and POST /objects/portfolio/start: one row per landscape cell, so the portfolio,
 * the landscape sentence and the object list count the same objects with the same scores. Steps follow each row's
 * score and freshness; trends and movement come from a fixed formula of the row index, never random, so tests and screenshots are stable. No names of people.
 */
import landscapeJson from "./landscape.json";
import sfLandscapeJson from "./sf-landscape.json";
import type { Landscape } from "../types";
import type { CycleStep, PortfolioRow } from "@/lib/api/next/portfolio";
import { formatModuleName } from "@/lib/format";

export const NONE_PORTFOLIO = Symbol("no-portfolio-fixture");
type Params = Record<string, string | number | boolean | undefined>;

/** ECC production plus the SuccessFactors run: the same 24 cells GET /landscape returns. */
const CELLS = [...(landscapeJson as unknown as Landscape).cells, ...(sfLandscapeJson as unknown as Landscape).cells];
/** Where the demo objects sit in the cycle, so every Home board column holds a card: compare+pass loads, compare otherwise re-scores,
 *  upload imports, clean with downloaded_at is being fixed, clean without it waits to export, anything else pulls. */
const STEPS: Record<string, { step: CycleStep; downloaded?: boolean; stale?: boolean }> = {
  business_partner: { step: "clean", downloaded: true }, controlling: { step: "clean", downloaded: true }, employee_central: { step: "clean", downloaded: true },
  accounts_payable: { step: "upload" }, compensation: { step: "upload" },
  sd_customer_master: { step: "compare" }, learning_management: { step: "compare" }, sd_sales_orders: { step: "score" },
  asset_accounting: { step: "pull", stale: true }, plant_maintenance: { step: "pull", stale: true },
};
const OWNERS = ["Data office", "Finance data team", "Supply chain data team", null];
const NOW = Date.parse("2026-08-04T08:00:00Z");
const DAY = 86_400_000;
const hex = (n: number, w: number) => n.toString(16).padStart(w, "0");

/** Where the object sits in the clean cycle, read from its scored run rather than cycled by row:
 *  never scored or stale data means pull again, below the 85 gate means fix records, at or over it means compare. */
export function stepFor(score: number | null | undefined, stale: boolean): CycleStep {
  if (score == null || stale) return "pull";
  return score >= 85 ? "compare" : "clean";
}

function build(): PortfolioRow[] {
  const rows: PortfolioRow[] = [];
  CELLS.forEach((cell, i) => {
    const mod = cell.module;
    const score = cell.score ?? 0;
    const trend = [4, 3, 2, 1, 0].map((k) => (k ? Math.max(0, Math.min(99, score - k * 2 - ((i + k) % 3))) : score));
    const o = STEPS[mod];
    const stale = o ? Boolean(o.stale) : (i * 5) % 40 > 30;
    const step = o ? o.step : stepFor(cell.score, stale);
    const runAt = new Date(NOW - ((i * 5) % 40) * DAY).toISOString();
    rows.push({
      module: mod,
      label: formatModuleName(mod),
      version_id: `f0000000-0000-4000-8000-${hex(i, 12)}`,
      run_at: runAt,
      system_id: cell.system_id,
      composite_score: cell.score,
      raw_score: cell.raw_score ?? cell.score,
      measured_score: cell.raw_score ?? cell.score,
      capped: Boolean(cell.capped),
      readiness: score >= 85 ? "pass" : score >= 70 ? "warn" : "fail",
      step,
      cycle: { number: 1 + (i % 4), step, since: new Date(NOW - (i % 9) * DAY).toISOString(), parent_run: step === "pull" ? null : `f0000000-0000-4000-8001-${hex(i, 12)}`, downloaded_at: o?.downloaded ? new Date(NOW - 2 * DAY).toISOString() : null, downloaded_by: null, imported_at: step === "compare" ? new Date(NOW - DAY).toISOString() : null },
      run_number: 5,
      owner: OWNERS[i % OWNERS.length],
      trend,
      previous_score: trend[3],
      new_issues: (i * 13) % 47,
      regressed: (i * 7) % 11,
      resolved: (i * 17) % 61,
      freshness: stale ? "stale" : "fresh",
      by_country: cell.score == null ? null : ["ZAF", "NAM", "BWA", "MOZ"].map((c, k) => {
        const records = 4200 - k * 900, sc = Math.max(0, Math.min(99, score + 3 - k * 4));
        return { country: c, records, failing_records: Math.round(records * (100 - sc) / 100), score: sc };
      }),
    });
  });
  return rows;
}

const ROWS = build();

export function portfolioRead(path: string, params: Params): unknown {
  if (path !== "/objects/portfolio") return NONE_PORTFOLIO;
  const q = String(params.q ?? "").toLowerCase();
  let rows = ROWS.filter((r) =>
    (!q || r.module.includes(q) || r.label.toLowerCase().includes(q)) &&
    (!params.system_id || r.system_id === params.system_id) &&
    (!params.owner || r.owner === params.owner) &&
    (!params.step || r.step === params.step) &&
    (!params.readiness || r.readiness === params.readiness));
  const sort = String(params.sort ?? "module");
  const key = sort.replace(/^-/, "") as keyof PortfolioRow;
  const dir = sort.startsWith("-") ? -1 : 1;
  rows = [...rows].sort((a, b) => {
    const x = a[key] ?? "", y = b[key] ?? "";
    return (x < y ? -1 : x > y ? 1 : 0) * dir || a.version_id.localeCompare(b.version_id);
  });
  const limit = Number(params.limit ?? 50), offset = Number(params.offset ?? 0);
  const page = rows.slice(offset, offset + limit);
  return { objects: page, total: rows.length, limit, offset, next_offset: offset + limit < rows.length ? offset + limit : null };
}

export function portfolioWrite(method: string, path: string, body: unknown): unknown {
  if (method !== "POST" || path !== "/objects/portfolio/start") return NONE_PORTFOLIO;
  return { queued: (body as { module_ids: string[] }).module_ids, skipped: [] };
}
