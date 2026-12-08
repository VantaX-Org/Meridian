"use client";

import { formatDate } from "@/lib/format";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import type { MyCertificate } from "@/lib/api/v2/academy";
import { certificateBadge } from "@/lib/v2/academy-status";
import { useMyAcademy } from "@/lib/v2/academy-queries";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Badge, Button, DataTable, EmptyState, ErrorState, PageHeader, Skeleton, type Column } from "@/ui/kit";
import { useCertActions, useLearnCrumbs } from "./util";
import "./learn.css";

/** Every certificate the learner holds, each with its PDF and its detail page. */
export function LearnCertificates() {
  useInterfaceLang();
  const fx = useFixture();
  const crumbs = useLearnCrumbs();
  const act = useCertActions();
  const q = useMyAcademy();
  const header = <PageHeader crumbs={crumbs({ label: t("My learning certificates") })} title={t("My learning certificates")} back={{ label: t("Learning"), href: withFixture("/learn", fx) }} />;
  if (q.isLoading) return <div className="mx-col">{header}<Skeleton lines={4} label={t("Loading your certificates")} /></div>;
  if (q.isError || !q.data) return <div className="mx-col">{header}<ErrorState heading={t("Certificates could not load")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /></div>;
  const rows = q.data.certificates;
  const cols: Column<MyCertificate>[] = [
    { key: "title", label: t("Certificate"), render: (c) => <Button variant="ghost" href={withFixture(`/learn/certificates/${c.id}`, fx)} title={t("Open this certificate")}>{c.title}</Button> },
    { key: "serial", label: t("Serial"), render: (c) => <span className="mx-num">{c.serial}</span> },
    { key: "issued", label: t("Issued"), render: (c) => formatDate(c.issued_at, "date") },
    { key: "expires", label: t("Expires"), render: (c) => (c.expires_at ? formatDate(c.expires_at, "date") : t("Never")) },
    { key: "status", label: t("Status"), render: (c) => { const b = certificateBadge(c.status); return <Badge tone={b.tone}>{b.word}</Badge>; } },
    { key: "act", label: t("Download"), render: (c) => <Button variant="ghost" title={t("Download this certificate as a PDF")} onClick={() => act.download(c)}>{t("Download PDF")}</Button> },
  ];
  return (
    <div className="mx-col">
      {header}
      {rows.length ? <DataTable label={t("My learning certificates")} rows={rows} rowKey={(c) => c.id} height={Math.min(10, rows.length + 1) * 48} columns={cols} />
        : <EmptyState heading={t("No certificates yet")} body={t("Pass a final assessment and your certificate appears here.")} />}
    </div>
  );
}
