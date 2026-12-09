"use client";

import { useQuery } from "@tanstack/react-query";
import { verifyCertificate, type CertificateVerification } from "@/lib/api/v2/academy";
import { useFixture } from "@/lib/api/v2/fixture";
import { formatDate } from "@/lib/format";
import { certificateBadge } from "@/lib/v2/academy-status";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Badge, EmptyState, ErrorState, PageHeader, Skeleton } from "@/ui/kit";
import "./learn.css";

const note = (s: CertificateVerification["status"]): string =>
  s === "valid" ? t("This certificate is genuine and current.")
    : s === "superseded" ? t("A newer version of this course was passed later. This certificate was genuine when it was issued.")
    : s === "expired" ? t("This certificate was genuine but its validity has ended.")
    : t("This certificate was withdrawn and is no longer valid.");

/** The page a certificate's verification link opens: the public facts of one serial and whether it still stands. */
export function CertificateVerify({ serial }: { serial: string }) {
  useInterfaceLang();
  const fx = useFixture();
  const q = useQuery({ queryKey: ["v2", "academy", fx, "verify", serial], queryFn: () => verifyCertificate(serial), retry: false });
  const header = <PageHeader crumbs={[{ label: t("Certificate") }]} title={t("Verify a certificate")} />;
  if (q.isLoading) return <div className="mx-col">{header}<Skeleton lines={4} label={t("Checking the certificate")} /></div>;
  const status = (q.error as { response?: { status?: number } } | null)?.response?.status;
  if (status === 404) return <div className="mx-col">{header}<EmptyState heading={t("No certificate has this serial")} body={t("Check the serial and try again.")} /></div>;
  const c = q.data;
  if (q.isError || !c) return <div className="mx-col">{header}<ErrorState heading={t("The certificate could not be checked")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /></div>;
  const b = certificateBadge(c.status);
  return (
    <div className="mx-col">
      {header}
      <section className="lr-cert" aria-label={t("Certificate")}>
        <p className="mx-muted">{c.tenant}</p>
        <h2 className="lr-cert-t">{c.title}</h2>
        <p role="status"><Badge tone={b.tone}>{b.word}</Badge> {note(c.status)}</p>
        <dl className="lr-facts">
          <div><dt>{t("Awarded to")}</dt><dd>{c.learner}</dd></div>
          <div><dt>{t("Serial")}</dt><dd className="mx-num">{c.serial}</dd></div>
          {c.version !== null ? <div><dt>{t("Version")}</dt><dd className="mx-num">{c.version}</dd></div> : null}
          {c.score_pct !== null ? <div><dt>{t("Score")}</dt><dd className="mx-num">{c.score_pct}%</dd></div> : null}
          <div><dt>{t("Issued")}</dt><dd>{formatDate(c.issued_at, "date")}</dd></div>
          <div><dt>{t("Valid until")}</dt><dd>{c.expires_at ? formatDate(c.expires_at, "date") : t("Never")}</dd></div>
        </dl>
      </section>
    </div>
  );
}
