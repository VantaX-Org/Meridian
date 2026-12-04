"use client";

import { useMemo } from "react";
import { t } from "@/lib/v2/i18n";
import { useWorkGroups } from "@/lib/v2/work-queries";
import { EmptyState, ErrorState, Lanes, Skeleton } from "@/ui/kit";
import { ruleLanes } from "./ruleLanes";

/** The rules of the object as severity lanes, with how many of their records are decided. Picking one filters the grid. */
export function RuleRail({ module, severity, picked, onPick, decided }: {
  module: string | null; severity?: string; picked: string | null; onPick: (id: string | null) => void; decided: Map<string, number>;
}) {
  const q = useWorkGroups({ module: module ?? undefined, severity: severity }, true);
  const lanes = useMemo(() => ruleLanes(q.data?.groups ?? [], picked, onPick, decided), [q.data, picked, onPick, decided]);
  return (
    <nav className="mx-fixrail" aria-label={t("Rules over tolerance")} data-testid="rule-rail">
      <h2 className="mx-fixrail-t">{t("Rules over tolerance")}</h2>
      {q.isPending ? <Skeleton label={t("Loading")} /> : q.isError ? <ErrorState onRetry={() => void q.refetch()} />
        : !q.data?.groups.length ? <EmptyState heading={t("No rule has open work.")} />
        : <Lanes label={t("Rules by severity")} lanes={lanes} emptyLane={t("Nothing here")} />}
    </nav>
  );
}
