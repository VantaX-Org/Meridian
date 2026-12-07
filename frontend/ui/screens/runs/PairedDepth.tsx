"use client";

/**
 * The depth of the paired run: source, projected and actual score, the waterfall between them, the plant by dimension
 * heatmap of the source run, and the cause clusters. Read from GET /depth/{module}/paired and GET /runs/{id}/cause-clusters.
 * A figure the data cannot carry (the S/4 actual before a load, a plant the keys do not hold) is an empty state with the reason.
 */
import { useQuery } from "@tanstack/react-query";
import { usePaired } from "@/lib/api/next/depth";
import { getRunCauseClusters } from "@/lib/api/v2/findings";
import { DIMENSIONS } from "@/lib/api/v2/types";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { moduleText } from "@/lib/v2/labels";
import { Badge, Card, DqsTriple, EmptyState, FailHeat, FieldChip, Skeleton, Waterfall } from "@/ui/kit";
import { score } from "../object/format";

export function PairedDepth({ module, runId }: { module: string | null; runId: string }) {
  useInterfaceLang();
  const p = usePaired(module ?? "", module ? runId : null);
  const cc = useQuery({ queryKey: ["next", "cause-clusters", runId], queryFn: () => getRunCauseClusters(runId), retry: false, staleTime: 60_000 });
  const d = p.data;
  const triple = { source: t("Source score"), projected: t("Projected target score"), actual: t("Actual target score"), na: t("Not available"), reasonSourceToProjected: d?.projected_reason ?? t("Mapping and cleaning change the score from source to target."), reasonProjectedToActual: t("The load changes it from projected to actual.") };
  const steps = (d?.waterfall ?? []).map((w, i) => ({ id: `${i}`, label: w.label, value: w.value, display: w.kind === "total" ? score(w.value) : `${w.value > 0 ? "+" : ""}${score(w.value)}`, sev: w.kind === "total" ? undefined : w.value >= 0 ? ("good" as const) : ("high" as const) }));
  const clusters = cc.data?.clusters ?? [];
  return (
    <>
      <Card title={t("Source, projected and actual")} sub={t("The score of the source run, what the target should score, and what it scored after the load.")}>
        {p.isLoading ? <Skeleton lines={3} label={t("Loading the scores")} />
          : d && module && d.source !== null
            ? <DqsTriple scores={[{ module, source: d.source, projected: d.projected, actual: d.actual, ...(d.actual_reason ? { actual_reason: d.actual_reason } : {}) }]} labels={triple} nameOf={moduleText} />
            : <EmptyState heading={t("No scores for this pair")} body={d?.reason ?? t("The paired scores could not be loaded for this comparison.")} />}
      </Card>
      <div className="mx-split">
        <Card title={t("Waterfall")} sub={t("Net change in score from source to target, step by step.")}>
          {p.isLoading ? <Skeleton lines={3} label={t("Loading the waterfall")} />
            : steps.length ? <Waterfall label={t("Score waterfall")} items={steps} />
              : <EmptyState heading={t("No waterfall yet")} body={d?.reason ?? t("The comparison has no steps to chart.")} />}
        </Card>
        <Card title={t("Cause clusters")} sub={t("Rules whose failing records overlap, with the value most of them share.")}>
          {cc.isLoading ? <Skeleton lines={3} label={t("Loading the clusters")} />
            : clusters.length
              ? <ul className="mx-list" data-testid="clusters">{clusters.slice(0, 6).map((c) => (
                <li key={c.rule_ids.join("|")}>
                  {c.rule_ids.slice(0, 4).map((r) => <span key={r}><FieldChip code={r} description={moduleText(module ?? "")} />{" "}</span>)}
                  <span className="mx-muted">{t("{n} shared records", { n: c.shared_records })}</span>
                  {c.shared_cause ? <> <Badge tone="watch">{c.shared_cause.text}</Badge></> : null}
                </li>))}</ul>
              : <EmptyState heading={t("No cause clusters")} body={cc.isError ? t("The clusters could not be loaded for this run.") : t("No two rules fail on mostly the same records in this run.")} />}
        </Card>
      </div>
      <Card title={t("Plants by dimension")} sub={t("Failing records of the source run, by plant and quality dimension.")}>
        {p.isLoading ? <Skeleton lines={3} label={t("Loading the plants")} />
          : d && d.plants.length
            ? <FailHeat ariaLabel={t("Failing records by plant and dimension")} none={t("None")} columns={DIMENSIONS.map((x) => ({ key: x.key, label: x.label }))} rows={d.plants.map((x) => ({ id: x.plant, head: x.label, cells: x.dimensions }))} />
            : <EmptyState heading={t("No plant split")} body={d?.reason ?? t("The record keys of this object carry no plant.")} />}
      </Card>
    </>
  );
}
