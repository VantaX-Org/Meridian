"use client";

import { useState } from "react";
import { labelText } from "@/lib/v2/labels";
import { useAcrossSystems, useGoldenRecords } from "@/lib/v2/mdm-queries";
import { t } from "@/lib/v2/i18n";
import type { MasterRecordSummary } from "@/types/api";
import { Button, Card, DataTable, EmptyState, ErrorState, FieldChip, Skeleton, StatTile, type Column } from "@/ui/kit";
import type { ObjectRun } from "@/ui/screens/object/useObjectRun";
import { Lead } from "./Lead";
import { useTabChat } from "./TabFrame";

const GOLDEN_PER_PAGE = 25;

/** The object's golden records, and the duplicate clusters that span systems. */
export function Golden({ o, system, module }: { o: ObjectRun; system: string; module: string }) {
  const [page, setPage] = useState(1);
  const g = useGoldenRecords(module, page);
  const x = useAcrossSystems(module);
  useTabChat(system, module, "golden", o.label, [t("How many golden records are pending review?")], () => ({
    text: t("{n} golden records exist for this object.", { n: g.data?.total ?? 0 }),
    evidence: (g.data?.records ?? []).slice(0, 3).map((r) => `${r.sap_object_key}: ${r.status}`),
  }));
  if (g.isLoading) return <Skeleton lines={6} label={t("Loading golden records")} />;
  if (g.isError || !g.data) return <ErrorState heading={t("Golden records could not be loaded.")} retryLabel={t("Try again")} onRetry={() => void g.refetch()} />;
  const cols: Column<MasterRecordSummary>[] = [
    { key: "k", label: t("Record"), render: (r) => <FieldChip code={r.sap_object_key} /> },
    { key: "s", label: t("Status"), render: (r) => labelText(r.status) },
    { key: "c", label: t("Confidence"), align: "end", sort: (r) => r.overall_confidence, render: (r) => <span className="mx-num">{Math.round(r.overall_confidence * (r.overall_confidence <= 1 ? 100 : 1))}%</span> },
    { key: "n", label: t("Sources"), align: "end", render: (r) => <span className="mx-num">{r.source_count}</span> },
    { key: "p", label: t("Pending issues"), align: "end", sort: (r) => r.pending_issues, render: (r) => <span className="mx-num">{r.pending_issues}</span> },
  ];
  const last = Math.max(1, Math.ceil(g.data.total / GOLDEN_PER_PAGE));
  const cl = x.data;
  const recs = g.data.records;
  const conf = (c: number) => (c > 1 ? c / 100 : c);
  const band = (lo: number, hi: number) => recs.filter((r) => conf(r.overall_confidence) >= lo && conf(r.overall_confidence) < hi).length;
  return (
    <div className="mx-col">
      <Lead tab="golden" title={t("Match confidence")} sentence={t("Confidence of the {n} golden records on this page.", { n: g.data.records.length })}
        bars={[{ id: "hi", label: t("90% or more"), value: band(0.9, 2), tone: "good" }, { id: "mid", label: t("70% to 90%"), value: band(0.7, 0.9), tone: "warn" }, { id: "lo", label: t("Under 70%"), value: band(-1, 0.7), tone: "bad" }]} />
      <dl className="mx-tiles">
        <StatTile label={t("Golden records")} value={g.data.total} note={t("Merged records across all systems")} />
        <StatTile label={t("Duplicate pairs across systems")} value={cl?.pairs ?? 0} note={t("Record pairs that describe the same thing")} />
      </dl>
      <Card title={t("Golden records")} action={<span className="mx-links"><Button variant="ghost" disabled={page <= 1} title={page <= 1 ? t("This is the first page.") : undefined} onClick={() => setPage(page - 1)}>{t("Previous page")}</Button><span className="mx-muted">{t("Page {p} of {n}", { p: page, n: last })}</span><Button variant="ghost" disabled={page >= last} title={page >= last ? t("This is the last page.") : undefined} onClick={() => setPage(page + 1)}>{t("Next page")}</Button></span>}>
        {g.data.records.length ? <DataTable id="object-golden" columns={cols} rows={g.data.records} rowKey={(r) => r.id} label={t("Golden records")} /> : <EmptyState heading={t("No golden records exist for this object yet.")} body={t("Run matching for this object to create golden records.")} />}
      </Card>
      <Card title={t("Duplicates across systems")}>
        {cl?.clusters.length ? (
          <ul className="mx-col">
            {cl.clusters.slice(0, 8).map((c) => (
              <li key={c.id}>{c.members.map((m) => <span key={`${m.system_id}:${m.key}`}><FieldChip code={m.key} description={m.text ?? undefined} />{" "}<span className="mx-muted">{m.system_name ?? ""}</span>{" "}</span>)}</li>
            ))}
          </ul>
        ) : <EmptyState heading={t("No duplicates span two systems.")} body={t("Duplicates across systems appear here after matching runs on both systems.")} />}
      </Card>
    </div>
  );
}
