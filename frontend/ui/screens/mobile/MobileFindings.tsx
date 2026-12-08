"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { getFindings } from "@/lib/api/v2/findings";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { isDenied } from "@/lib/v2/denied";
import { whole } from "@/lib/v2/format";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { labelText } from "@/lib/v2/labels";
import { DeniedState, EmptyState, ErrorState, PageHeader, SeverityPill, Skeleton, usePhone } from "@/ui/kit";
import { useCrumbs } from "@/ui/screens/flow";
import { FindingsBoard } from "@/ui/screens/work/FindingsBoard";
import { sevLabel, sevOf } from "@/ui/screens/work/shared";
import "./mobile.css";

/** Findings on a phone: one card per failing rule, worst first, each opening the single-finding screen. Same read as the desktop board. */
export function MobileFindings() {
  useInterfaceLang();
  const fx = useFixture();
  const crumbs = useCrumbs();
  const q = useQuery({ queryKey: ["v2", "mobile-findings", fx], queryFn: () => getFindings({}), retry: false });
  if (isDenied(q.error)) return <DeniedState />;
  if (q.isLoading) return <Skeleton lines={6} label={t("Loading the findings")} />;
  if (q.error) return <ErrorState heading={t("The findings could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const rows = q.data?.findings ?? [];
  return (
    <div className="mx-m" data-testid="mobile-findings">
      <PageHeader crumbs={crumbs("work", t("Findings"))} title={t("Findings")} />
      {rows.length === 0 ? <EmptyState heading={t("No failing rules")} body={t("Nothing is failing right now.")} /> : (
        <ul className="mx-m-list" aria-label={t("Failing rules, worst first")}>
          {rows.map((f) => (
            <li key={f.id}>
              <Link className="mx-m-row" href={withFixture(`/work/findings/${encodeURIComponent(f.id)}`, fx)} title={t("Open this finding")}>
                <span>
                  {f.business_name || f.remediation_text || f.check_id}
                  <span className="mx-m-row-s">{labelText(f.module)}</span>
                  <SeverityPill sev={sevOf(f.severity)} label={sevLabel(f.severity)} />
                </span>
                <span className="mx-m-n">{t("{n} failing", { n: whole(f.affected_count) })}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** The findings route: the compact list on a phone, the board elsewhere. */
export function FindingsRoute() {
  return usePhone() ? <MobileFindings /> : <FindingsBoard />;
}
