"use client";

import { formatDate } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { Badge, Button } from "@/ui/kit";
import { certificateBadge } from "@/lib/v2/academy-status";

export interface FaceData { title: string; serial: string; score_pct: number | null; issued_at: string; expires_at: string | null; status: "valid" | "superseded" | "expired" | "revoked" }

/** The certificate as a card: what was passed, the serial, when, and the two actions. */
export function CertificateFace({ cert, onDownload, onCopy }: { cert: FaceData; onDownload: () => void; onCopy: () => void }) {
  const b = certificateBadge(cert.status);
  return (
    <section className="lr-cert" aria-label={t("Certificate")}>
      <p className="mx-muted">{t("Certificate of completion")}</p>
      <h2 className="lr-cert-t">{cert.title}</h2>
      <dl className="lr-facts">
        <div><dt>{t("Serial")}</dt><dd className="mx-num">{cert.serial}</dd></div>
        {cert.score_pct !== null ? <div><dt>{t("Score")}</dt><dd className="mx-num">{cert.score_pct}%</dd></div> : null}
        <div><dt>{t("Issued")}</dt><dd>{formatDate(cert.issued_at, "date")}</dd></div>
        <div><dt>{t("Expires")}</dt><dd>{cert.expires_at ? formatDate(cert.expires_at, "date") : t("Never")}</dd></div>
        <div><dt>{t("Status")}</dt><dd><Badge tone={b.tone}>{b.word}</Badge></dd></div>
      </dl>
      <span className="lr-row">
        <Button variant="primary" title={t("Download this certificate as a PDF")} onClick={onDownload}>{t("Download PDF")}</Button>
        <Button variant="secondary" title={t("Copy the link anyone can use to check this certificate")} onClick={onCopy}>{t("Copy verification link")}</Button>
      </span>
    </section>
  );
}
