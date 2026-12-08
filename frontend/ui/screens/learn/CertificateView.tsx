"use client";

import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { useMyAcademy } from "@/lib/v2/academy-queries";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Button, EmptyState, ErrorState, PageHeader, Skeleton } from "@/ui/kit";
import { CertificateFace } from "./parts/CertificateFace";
import { useCertActions, useLearnCrumbs } from "./util";
import "./learn.css";

export function CertificateView({ id }: { id: string }) {
  useInterfaceLang();
  const fx = useFixture();
  const crumbs = useLearnCrumbs();
  const act = useCertActions();
  const q = useMyAcademy();
  const cert = q.data?.certificates.find((c) => c.id === id);
  const header = <PageHeader crumbs={crumbs({ label: cert?.title ?? t("Certificate") })} title={cert?.title ?? t("Certificate")} back={{ label: t("Learning"), href: withFixture("/learn", fx) }} />;
  if (q.isLoading) return <div className="mx-col">{header}<Skeleton lines={4} label={t("Loading the certificate")} /></div>;
  if (q.isError) return <div className="mx-col">{header}<ErrorState heading={t("The certificate could not load")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /></div>;
  if (!cert) return <div className="mx-col">{header}<EmptyState heading={t("This certificate was not found")} body={t("It may belong to another person.")} action={<Button variant="secondary" href={withFixture("/learn", fx)} title={t("Back to your learning")}>{t("Back to learning")}</Button>} /></div>;
  return <div className="mx-col">{header}<CertificateFace cert={cert} onDownload={() => void act.download(cert)} onCopy={() => void act.copy(cert)} /></div>;
}
