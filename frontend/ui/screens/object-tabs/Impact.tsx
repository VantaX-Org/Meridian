"use client";

/** Object Lineage tab (p10): the KPIs, processes and features this run's failing rules reach. GET /lineage/impact/{version_id}. */
import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { getImpact, type ImpactRow } from "@/lib/api/v2/lineage";
import { whole } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { Exposure } from "@/ui/screens/insights/Exposure";
import { Card, DataTable, EmptyState, ErrorState, FieldChip, Skeleton } from "@/ui/kit";

const typeText = (x: string) => ({ kpi: t("KPI"), process: t("Process"), feature: t("Feature") })[x] ?? x;

/** What the failures reach, and the open documents sitting on the records with errors. */
export function ImpactCard({ runId }: { runId: string | null }) {
  return <><Reach runId={runId} />{runId ? <Exposure versionId={runId} /> : null}</>;
}

function Reach({ runId }: { runId: string | null }) {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["v2", "lineage-impact", fx, runId] as const, queryFn: () => getImpact(runId as string), enabled: !!runId, retry: false });
  const title = t("What this run's failures reach");
  if (!runId) return <Card title={title}><EmptyState heading={t("No run")} body={t("Pick a run to see what its failing rules reach.")} /></Card>;
  if (q.isPending) return <Card title={title}><Skeleton lines={5} label={t("Loading the impact")} /></Card>;
  if (q.isError || !q.data) return <Card title={title}><ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /></Card>;
  const d = q.data;
  const rows = [...d.kpis, ...d.processes, ...d.features];
  return (
    <Card title={title} sub={t("Failing rules followed through lineage model {v} to the KPIs, processes and features they feed.", { v: d.model_version })}>
      {rows.length === 0 ? <EmptyState heading={t("Nothing reached")} body={t("No failing rule of this run feeds a KPI, process or feature in the lineage model.")} /> : (
        <DataTable<ImpactRow> label={title} rows={rows} rowKey={(r) => `${r.type}:${r.id}`} height={320}
          columns={[
            { key: "type", label: t("Kind"), render: (r) => typeText(r.type) },
            { key: "what", label: t("Reaches"), render: (r) => <FieldChip code={r.id} description={r.label} /> },
            { key: "findings", label: t("Failing rules"), align: "end", sort: (r) => r.findings, render: (r) => whole(r.findings) },
            { key: "records", label: t("Records affected"), align: "end", sort: (r) => r.records_affected, render: (r) => whole(r.records_affected) },
            { key: "sev", label: t("Worst severity"), render: (r) => r.worst_severity ?? t("None") },
            { key: "hops", label: t("Steps away"), align: "end", sort: (r) => r.min_hops, render: (r) => whole(r.min_hops) },
            ...(d.cost_available ? [{ key: "cost", label: t("Cost at risk"), align: "end" as const, sort: (r: ImpactRow) => r.cost_at_risk ?? 0, render: (r: ImpactRow) => r.cost_at_risk == null ? t("Not costed") : whole(r.cost_at_risk) }] : []),
            { key: "rules", label: t("Rules"), render: (r) => r.check_ids.join(", ") },
          ]} />
      )}
      {d.unmapped_checks.length ? <p className="mx-muted">{t("Not placed in the lineage model: {ids}", { ids: d.unmapped_checks.join(", ") })}</p> : null}
    </Card>
  );
}
