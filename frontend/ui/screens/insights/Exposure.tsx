"use client";

/**
 * Open documents on records with errors, per measure. Each figure is the stored value of documents that can be listed; nothing
 * is converted, added across currencies or presented as a loss. A table that was not read shows no amount.
 */
import { useState } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { getExposure, getExposureDocuments, type ExposureRow } from "@/lib/api/v2/exposure";
import { useFixture } from "@/lib/api/v2/fixture";
import { formatDate } from "@/lib/format";
import { amountsText } from "@/lib/v2/amounts";
import { whole } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { Button, Card, DataTable, EmptyState, ErrorState, FieldChip, Skeleton } from "@/ui/kit";
import { EvidenceLine } from "@/ui/screens/mdm/catalogue/EvidenceLine";

const METRIC: Record<string, () => string> = {
  exposure_open_payables: () => t("Open payables of vendors with failing records"),
  exposure_open_receivables: () => t("Open receivables of customers with failing records"),
  exposure_open_purchase_orders: () => t("Open purchase orders"),
  exposure_open_sales_orders: () => t("Open sales orders"),
  exposure_invoices_in_process: () => t("Invoices in process"),
  exposure_billing_not_posted: () => t("Billing documents not posted"),
};
const metricText = (m: string) => METRIC[m]?.() ?? m.replace(/^exposure_/, "").replace(/_/g, " ");
const REASON: Record<string, () => string> = { not_read: () => t("Not read"), evidence_purged: () => t("The evidence was removed") };

function Documents({ metric, versionId }: { metric: string; versionId: string }) {
  const fx = useFixture();
  const q = useInfiniteQuery({
    queryKey: ["v2", "exposure-documents", fx, metric, versionId], retry: false, initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) => getExposureDocuments(metric, versionId, 50, pageParam), getNextPageParam: (p) => p.next ?? undefined,
  });
  if (q.isPending) return <Skeleton lines={3} label={t("Loading the documents")} />;
  if (q.isError) return <ErrorState heading={t("The documents could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const rows = q.data.pages.flatMap((p) => p.items);
  if (!rows.length) return <EmptyState heading={t("No document of this kind")} />;
  return (
    <div className="mx-col">
      <DataTable label={t("Documents behind the figure")} rows={rows} rowKey={(d) => `${d.doc_key}-${d.master_key}`} height={220}
        columns={[
          { key: "d", label: t("Document"), render: (d) => <code className="mx-code">{d.doc_key}</code> },
          { key: "m", label: t("Record"), render: (d) => <code className="mx-code">{d.master_key}</code> },
          { key: "t", label: t("Date"), render: (d) => (d.date ? formatDate(d.date, "date") : t("n/a")) },
          { key: "a", label: t("Amount"), align: "end", render: (d) => (d.amount == null || !d.currency ? t("No amount") : amountsText({ [d.currency]: d.amount })) },
          { key: "c", label: t("Rules"), render: (d) => d.check_ids.map((c) => <FieldChip key={c} code={c} />) },
        ]} />
      {q.hasNextPage ? <Button variant="secondary" disabled={q.isFetchingNextPage} onClick={() => void q.fetchNextPage()}>{t("Show more")}</Button> : null}
    </div>
  );
}

export function Exposure({ versionId }: { versionId: string | null | undefined }) {
  const fx = useFixture();
  const [open, setOpen] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["v2", "exposure", fx, versionId], queryFn: () => getExposure(versionId as string), enabled: !!versionId, retry: false });
  const title = t("Open documents on records with errors");
  if (!versionId) return <Card title={title}><EmptyState heading={t("No run")} body={t("Pick a run to see the open documents on its records with errors.")} /></Card>;
  if (q.isPending) return <Card title={title}><Skeleton lines={3} label={t("Loading open documents")} /></Card>;
  if (q.isError) return <Card title={title}><ErrorState heading={t("Open documents could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /></Card>;
  const { evidence, rows } = q.data;
  const listed = rows.filter((r) => r.documents > 0 || r.reason);
  return (
    <Card title={title} sub={t("Every amount is the stored value of the documents listed. Amounts are not converted or added together.")}>
      {!evidence ? <EmptyState heading={t("Open documents have not been read for this system.")} />
        : !listed.length ? <EmptyState heading={t("No open document on a record with errors")} />
        : (
          <div className="mx-col">
            <DataTable<ExposureRow> label={t("Open documents by measure")} rows={listed} rowKey={(r) => r.metric} height={Math.min(300, 60 + listed.length * 34)}
              onSelect={(r) => setOpen(open === r.metric || r.reason ? null : r.metric)}
              expand={{ id: open, height: 300, render: (r) => <Documents metric={r.metric} versionId={versionId} /> }}
              columns={[
                { key: "m", label: t("Measure"), sort: (r) => metricText(r.metric), render: (r) => metricText(r.metric) },
                { key: "d", label: t("Documents"), align: "end", sort: (r) => r.documents, render: (r) => (r.reason ? "" : whole(r.documents)) },
                { key: "a", label: t("Amounts"), render: (r) => (r.reason ? (REASON[r.reason]?.() ?? r.reason) : (amountsText(r.by_currency ?? (r.amount != null && r.currency ? { [r.currency]: r.amount } : null)) ?? t("Count only"))) },
                { key: "c", label: t("Rules"), render: (r) => r.check_ids.map((c) => <FieldChip key={c} code={c} />) },
              ]} />
            <p className="mx-muted">{t("Select a measure to list its documents.")}</p>
          </div>
        )}
      <EvidenceLine evidence={evidence} />
    </Card>
  );
}
