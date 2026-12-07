"use client";

import { useState } from "react";
import { useCrumbs } from "@/ui/screens/flow";
import { getStewardMetrics } from "@/lib/api/v2/stewardship";
import { t } from "@/lib/v2/i18n";
import { labelText } from "@/lib/v2/labels";
import { BarList, Card, DataTable, EmptyState, KpiStrip, PageHeader, useAletheiaScope } from "@/ui/kit";
import type { Severity } from "@/ui/kit/SeverityStrip";
import { whole } from "@/lib/v2/format";
import { Gate, useQ } from "./common";
import { StewardBoard } from "./StewardBoard";
import { StewardQueue } from "./StewardQueue";

const pct = (v: number | null | undefined) => (v === null || v === undefined ? t("n/a") : `${Math.round(v * (v <= 1 ? 100 : 1))}%`);
const word = labelText;
/** Tone per status: overdue and rejected stop, escalated warns, done is good. "good" is a tone the bars already style but the kit type omits. */
const TONE: Record<string, Severity> = { overdue: "critical", rejected: "critical", escalated: "high", open: "medium", in_progress: "info", resolved: "good" as Severity, done: "good" as Severity };

export function Stewardship() {
  const crumbs = useCrumbs();
  const q = useQ(["stewardship-metrics"], () => getStewardMetrics());
  const d = q.data;
  const [status, setStatus] = useState<string | null>(null);
  useAletheiaScope({
    key: "stewardship",
    label: t("Stewardship"),
    suggestions: [t("What is the backlog?"), t("Who has overdue items?")],
    answer: () => ({
      text: d
        ? t("{backlog} items are waiting and {overdue} are overdue. SLA compliance is {sla}.", { backlog: d.backlog_total, overdue: d.overdue_count, sla: pct(d.sla_compliance_rate) })
        : t("The stewardship numbers are still loading."),
    }),
  });
  return (
    <>
      <PageHeader crumbs={crumbs("people",t("Stewardship"))} title={t("Stewardship")} context={t("Backlog, SLA and who is carrying it")} />
      <Gate q={q} label={t("Loading stewardship")}>
        {(m) => (
          <div className="mx-col">
            <KpiStrip label={t("Stewardship summary")} cells={[
              { label: t("Backlog"), value: whole(m.backlog_total), note: t("Open stewardship tasks") },
              { label: t("Overdue"), value: whole(m.overdue_count), note: t("Past their SLA due date") },
              { label: t("SLA compliance"), value: pct(m.sla_compliance_rate), note: t("Tasks closed within their SLA") },
              { label: t("AI acceptance"), value: pct(m.ai_acceptance_rate), note: t("AI suggestions stewards accepted") },
            ]} />
            <Card title={t("By status")}>
              {Object.keys(m.items_by_status).length === 0 ? <EmptyState heading={t("No items")} body={t("Nothing waits here. Choose another view.")} /> : (
                <BarList label={t("Items by status")} items={Object.entries(m.items_by_status).map(([k, v]) => ({ id: k, label: word(k), value: v, display: whole(v), sev: TONE[k] }))} onSelect={(id) => setStatus(status === id ? null : id)} selected={status} />
              )}
            </Card>
            <Card title={t("By type")} sub={t("Average hours to resolve")}>
              {Object.keys(m.items_by_type).length === 0 ? <EmptyState heading={t("No items")} body={t("Nothing waits here. Choose another view.")} /> : (
                <BarList label={t("Items by type")} items={Object.entries(m.items_by_type).map(([k, v]) => {
                  const h = m.avg_resolution_hours_by_type?.[k];
                  return { id: k, label: word(k), value: v, display: h === undefined ? whole(v) : `${whole(v)}, ${Math.round(h)} h` };
                })} />
              )}
            </Card>
            <Card title={t("By steward")}>
              {!m.steward_breakdown || m.steward_breakdown.length === 0 ? (
                <EmptyState heading={t("No steward breakdown")} body={t("The breakdown appears once items are assigned to people.")} />
              ) : (
                <DataTable
                  label={t("Stewards")}
                  rows={m.steward_breakdown}
                  rowKey={(s) => s.user_id}
                  columns={[
                    { key: "name", label: t("Steward"), render: (s) => s.name ?? s.user_id },
                    { key: "open", label: t("Open"), align: "end", sort: (s) => s.open, render: (s) => whole(s.open) },
                    { key: "resolved", label: t("Resolved"), align: "end", sort: (s) => s.resolved, render: (s) => whole(s.resolved) },
                    { key: "overdue", label: t("Overdue"), align: "end", sort: (s) => s.overdue, render: (s) => whole(s.overdue) },
                  ]}
                />
              )}
            </Card>
            <StewardBoard />
            <StewardQueue status={status} onStatus={setStatus} />
          </div>
        )}
      </Gate>
    </>
  );
}
