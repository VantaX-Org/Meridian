"use client";

import { useQuery } from "@tanstack/react-query";
import { getScenarios } from "@/lib/api/v2/key-forecast";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { whole } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { Button, EmptyState, ErrorState, Skeleton, StatTile, useSheet } from "@/ui/kit";

/** The Keys tab of a pair: the newest key forecast between these two systems as four counts and a link, or the way to start one. */
export function PairKeys({ sourceId, targetId }: { sourceId: string; targetId: string }) {
  const fx = useFixture();
  const sheet = useSheet();
  const q = useQuery({ queryKey: ["v2", "key-scenarios", fx], queryFn: getScenarios, staleTime: 10000 });
  const body = q.isPending ? <Skeleton lines={3} label={t("Loading forecasts")} />
    : q.isError || !q.data ? <ErrorState heading={t("The forecasts could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
    : (() => {
      const hit = q.data.items.filter((s) => s.status !== "archived" && s.target.system_id === targetId && s.sources.some((x) => x.system_id === sourceId))
        .sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
      if (!hit) return <EmptyState heading={t("No key forecast for these two systems")} action={<Button variant="primary" onClick={() => sheet.open("key-scenario", { target: targetId, source: sourceId })}>{t("Forecast keys")}</Button>} />;
      const sum = Object.values(hit.latest_run?.summary ?? {});
      const add = (k: "compared" | "same_object" | "different_object" | "needs_decision") => whole(sum.reduce((n, o) => n + o[k], 0));
      return (
        <div className="mx-col" id="mx-pair-panel-keys" role="tabpanel">
          {sum.length ? (
            <dl className="mx-tiles">
              <StatTile label={t("Keys compared")} value={add("compared")} />
              <StatTile label={t("Same object")} value={add("same_object")} />
              <StatTile label={t("Different object under one number")} value={add("different_object")} />
              <StatTile label={t("To decide")} value={add("needs_decision")} />
            </dl>
          ) : <p className="mx-muted">{t("Not forecast yet")}</p>}
          <p><Button variant="secondary" href={withFixture(`/load/keys/${hit.id}`, fx)}>{hit.name}</Button></p>
        </div>
      );
    })();
  return <div className="mx-col">{body}</div>;
}
