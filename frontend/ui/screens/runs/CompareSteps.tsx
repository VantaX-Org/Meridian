"use client";

import { formatInt } from "@/lib/format";
import { useCompareMulti, useRuns } from "@/lib/api/next/runs";
import type { VersionHead } from "@/lib/api/v2/runs";
import { DIMENSIONS } from "@/lib/api/v2/types";
import { t } from "@/lib/v2/i18n";
import { Card, ErrorState, Skeleton } from "@/ui/kit";
import { runScore, runTitle, scoreText } from "./util";

/** Average of one dimension over the objects a run scored; null when no object carries it. */
function dimScore(h: VersionHead | null, dim: string): number | null {
  const v = Object.values(h?.dqs_summary ?? {}).map((s) => s.dimension_scores?.[dim]).filter((x): x is number => typeof x === "number");
  return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
}

const delta = (a: number | null, b: number | null) => (a === null || b === null ? t("n/a") : `${b - a >= 0 ? "+" : ""}${scoreText(b - a)}`);

/**
 * Every step between consecutive runs, oldest first: the score and dimension change from the run heads, and the
 * records newly failing, worse, fixed and still failing from GET /versions/compare/multi.
 */
export function CompareSteps({ ids }: { ids: readonly string[] }) {
  const q = useCompareMulti(ids);
  const { heads } = useRuns(ids);
  if (ids.length < 2) return null;
  const head = (id: string) => heads[ids.indexOf(id)] ?? null;
  const name = (id: string) => { const h = head(id); return h ? runTitle(h) : id.slice(0, 8); };
  const steps = q.data?.steps ?? [];
  return (
    <Card title={t("Step by step")} sub={t("Each run against the one before it, oldest first.")}>
      {q.isLoading ? <Skeleton lines={4} label={t("Loading the comparison")} /> : q.isError ? <ErrorState heading={t("The comparison could not be loaded.")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /> : (
        <div className="mx-table" data-testid="compare-steps">
          <table aria-label={t("Change between each pair of runs")}>
            <thead>
              <tr>
                <th scope="col">{t("Step")}</th>
                <th scope="col">{t("Score change")}</th>
                {DIMENSIONS.map((d) => <th scope="col" key={d.key}>{d.label}</th>)}
                <th scope="col">{t("Newly failing")}</th>
                <th scope="col">{t("Got worse")}</th>
                <th scope="col">{t("Fixed")}</th>
                <th scope="col">{t("Still failing")}</th>
              </tr>
            </thead>
            <tbody>
              {steps.map((s) => {
                const a = head(s.v1);
                const b = head(s.v2);
                return (
                  <tr key={`${s.v1}/${s.v2}`}>
                    <th scope="row">{t("{from} to {to}", { from: name(s.v1), to: name(s.v2) })}</th>
                    <td>{delta(a ? runScore(a) : null, b ? runScore(b) : null)}</td>
                    {DIMENSIONS.map((d) => <td key={d.key}>{delta(dimScore(a, d.key), dimScore(b, d.key))}</td>)}
                    <td>{formatInt(s.totals.new ?? 0)}</td>
                    <td>{formatInt(s.totals.regressed ?? 0)}</td>
                    <td>{formatInt(s.totals.resolved ?? 0)}</td>
                    <td>{formatInt(s.totals.persisting ?? 0)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
