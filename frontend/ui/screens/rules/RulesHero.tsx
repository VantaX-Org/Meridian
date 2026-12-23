"use client";

import { formatModuleName } from "@/lib/format";
import { DIMENSIONS } from "@/lib/api/v2/types";
import { t } from "@/lib/v2/i18n";
import { Heatmap, type HeatRow } from "@/ui/kit";
import { useRuleCoverageMatrix } from "./queries";
import { useGateReviews } from "./gateQueries";

/** Five rules in a cell is the thin line the coverage matrix uses; a cell at or above it reads full. */
const FULL = 5;

/** The Rules stage visual: the weakest objects by rule coverage, one cell per DAMA dimension, from GET /rules/coverage. */
export function RulesHero() {
  const q = useRuleCoverageMatrix();
  const gate = useGateReviews();
  const m = q.data;
  if (q.isError) return <p className="mx-muted" role="status">{t("Coverage could not be loaded")}</p>;
  if (!m) return <p className="mx-muted" role="status">{t("Loading")}</p>;
  if (m.objects.length === 0) return <p className="mx-muted" role="status">{t("No rule covers an object yet")}</p>;
  const rows: HeatRow[] = [...m.objects].sort((a, b) => a.total - b.total).slice(0, 5).map((o) => ({
    module: o.module,
    scores: Object.fromEntries(m.dimensions.map((d) => [d, Math.min(100, ((o.by_dimension[d] ?? 0) / FULL) * 100)])),
  }));
  return (
    <>
      <Heatmap rows={rows} dimensions={m.dimensions} nameOf={formatModuleName} dimName={(d) => DIMENSIONS.find((x) => x.key === d)?.label ?? d}
        naLabel={t("n/a")} ariaLabel={t("Rule coverage of the five objects with the fewest rules, by dimension")} />
      {gate.available && gate.open > 0 ? <p role="status">{t("Sample reviews waiting: {n}", { n: gate.open })}</p> : null}
    </>
  );
}
