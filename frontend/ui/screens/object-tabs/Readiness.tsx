"use client";

import { useReadiness } from "@/lib/v2/object-queries";
import { t } from "@/lib/v2/i18n";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import type { ReadinessCell } from "@/lib/api/v2/object";
import { Button, Card, DataTable, EmptyState, ErrorState, Skeleton, StatTile, type Column } from "@/ui/kit";
import { score } from "@/ui/screens/object/format";
import type { ObjectRun } from "@/ui/screens/object/useObjectRun";
import { Lead } from "./Lead";
import { useTabChat } from "./TabFrame";
import { TopFixesCard } from "./TopFixes";

const VERDICT = { go: () => t("Ready"), at_risk: () => t("At risk"), no_go: () => t("Blocked") } as const;

/** Go or no go for this object in each migration wave. */
export function Readiness({ o, system, module }: { o: ObjectRun; system: string; module: string }) {
  const q = useReadiness();
  const fx = useFixture();
  const rows = (q.data?.cells ?? []).filter((c) => c.module === module);
  useTabChat(system, module, "readiness", o.label, [t("What blocks the next wave?")], () => ({
    text: rows.length ? t("{n} waves are not ready.", { n: rows.filter((r) => r.verdict !== "go").length }) : t("This object is in no wave yet."),
    evidence: rows.slice(0, 3).map((r) => `${r.wave}: ${VERDICT[r.verdict]()}`),
  }));
  if (q.isLoading) return <Skeleton lines={4} label={t("Loading readiness")} />;
  if (q.isError) return <ErrorState heading={t("Readiness could not be loaded.")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const cols: Column<ReadinessCell>[] = [
    { key: "w", label: t("Wave"), render: (r) => r.wave },
    { key: "v", label: t("Verdict"), render: (r) => VERDICT[r.verdict]() },
    { key: "s", label: t("Score"), align: "end", sort: (r) => r.score ?? 0, render: (r) => <span className="mx-num">{r.score === null ? "-" : score(r.score)}</span> },
    { key: "th", label: t("Threshold"), align: "end", render: (r) => <span className="mx-num">{r.threshold == null ? "-" : score(r.threshold)}</span> },
    { key: "b", label: t("Blockers"), align: "end", sort: (r) => r.blocker_count, render: (r) => <span className="mx-num">{r.blocker_count}</span> },
    { key: "r", label: t("Records blocked"), align: "end", sort: (r) => r.records_blocked, render: (r) => <span className="mx-num">{r.records_blocked}</span> },
  ];
  return (
    <div className="mx-col">
      <Lead tab="readiness" title={t("Waves by verdict")} sentence={t("{n} of {m} waves are ready for this object.", { n: rows.filter((r) => r.verdict === "go").length, m: rows.length })}
        bars={[{ id: "go", label: VERDICT.go(), value: rows.filter((r) => r.verdict === "go").length, tone: "good" }, { id: "at_risk", label: VERDICT.at_risk(), value: rows.filter((r) => r.verdict === "at_risk").length, tone: "warn" }, { id: "no_go", label: VERDICT.no_go(), value: rows.filter((r) => r.verdict === "no_go").length, tone: "bad" }]} />
      <dl className="mx-tiles">
        <StatTile label={t("Waves planned")} value={rows.length} note={t("Load waves that include this object")} />
        <StatTile label={t("Waves ready to load")} value={rows.filter((r) => r.verdict === "go").length} note={t("Waves with a go verdict")} />
        <StatTile label={t("Blocking findings")} value={rows.reduce((n, r) => n + r.blocker_count, 0)} note={t("Findings that stop a wave from loading")} />
      </dl>
      <Card title={t("Readiness by wave")}>
        {rows.length ? <DataTable id="object-readiness" columns={cols} rows={rows} rowKey={(r) => r.wave} label={t("Readiness by wave")} /> : <EmptyState heading={t("This object is not planned into a wave yet.")} body={t("Add the object to a wave in the load plan to see its readiness here.")} action={<Button href={withFixture("/load/plan", fx)}>{t("Open the load plan")}</Button>} />}
      </Card>
      <TopFixesCard module={module} systemId={o.systemId} runId={o.runId} />
    </div>
  );
}
