"use client";

import { useState } from "react";
import { t } from "@/lib/v2/i18n";
import { formatModuleName } from "@/lib/format";
import type { FixBand, FixRuleQuality } from "@/lib/api/v2/fix-drafts";
import { Card, DataTable, EmptyState, ErrorState, Field, FieldChip, Select, Skeleton, StatTile } from "@/ui/kit";
import { pct } from "./format";
import { useFixQuality, useRuleNames } from "./queries";

const bandLabel = (b: string) => ({ high: t("High"), medium: t("Medium"), low: t("Low") })[b] ?? b;

/** Calibration verdict for one band: the promise sits inside, above or below the 95% interval of what stewards kept. */
function verdict(b: FixBand, minN: number): string {
  if (b.decided < minN || b.low == null || b.high == null) return t("Too few decisions");
  if (b.promised > b.high) return t("Overconfident");
  if (b.promised < b.low) return t("Underconfident");
  return t("Calibrated");
}

/** Fix quality per object: open issues with a proposed fix, how often stewards keep it, and band calibration. */
export function FixQuality() {
  const q = useFixQuality();
  const mods = q.data?.modules ?? [];
  const [pick, setPick] = useState("");
  const m = mods.find((x) => x.module === pick) ?? mods[0];
  const names = useRuleNames(m ? m.rules.map((r) => r.check_id) : []);
  if (q.isLoading) return <Skeleton lines={4} label={t("Loading")} />;
  if (q.isError) return <ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  if (!m) return <EmptyState heading={t("No fix quality yet")} body={t("Fix quality shows once a run has open issues.")} />;
  const minN = q.data?.min_n ?? 0;
  return (
    <Card title={t("Fix quality")} sub={t("Open issues with a proposed fix, how often stewards keep it, and whether each confidence band keeps its promise")}>
      <div className="mx-rules-row">
        <Field label={t("Object")}>
          <Select value={m.module} onChange={(e) => setPick(e.target.value)} options={mods.map((x) => ({ value: x.module, label: `${x.module} ${formatModuleName(x.module)}` }))} />
        </Field>
      </div>
      <dl className="mx-tiles">
        <StatTile label={t("Issues with a proposed fix")} value={pct(m.coverage)} note={t("{n} of {total} open issues", { n: m.with_fix, total: m.open })} bar={(m.coverage ?? 0) * 100} />
        <StatTile label={t("Fixes kept")} value={pct(m.acceptance)} note={t("{n} of {total} decided fixes", { n: m.kept, total: m.decided })} bar={(m.acceptance ?? 0) * 100} />
      </dl>
      <DataTable
        columns={[
          { key: "b", label: t("Confidence band"), render: (b: FixBand) => bandLabel(b.band) },
          { key: "p", label: t("Promised"), render: (b) => <span className="mx-num">{pct(b.promised)}</span>, align: "end" },
          { key: "k", label: t("Kept"), render: (b) => <span className="mx-num">{pct(b.share)}</span>, align: "end" },
          { key: "i", label: t("95% range"), render: (b) => (b.low == null || b.high == null ? t("n/a") : <span className="mx-num">{`${pct(b.low)} - ${pct(b.high)}`}</span>), align: "end" },
          { key: "d", label: t("Decided"), render: (b) => <span className="mx-num">{b.decided}</span>, align: "end" },
          { key: "v", label: t("Verdict"), render: (b) => verdict(b, minN) },
        ]}
        rows={m.bands}
        rowKey={(b) => b.band}
        label={t("Calibration by confidence band")}
      />
      <DataTable
        columns={[
          { key: "r", label: t("Rule"), render: (r: FixRuleQuality) => <FieldChip code={r.check_id} description={names.data?.names[r.check_id] ?? undefined} />, sort: (r) => r.check_id },
          { key: "o", label: t("Open issues"), render: (r) => <span className="mx-num">{r.open}</span>, sort: (r) => r.open, align: "end" },
          { key: "c", label: t("With a proposed fix"), render: (r) => <span className="mx-num">{pct(r.coverage)}</span>, sort: (r) => r.coverage ?? -1, align: "end" },
          { key: "a", label: t("Fixes kept"), render: (r) => <span className="mx-num">{pct(r.acceptance)}</span>, sort: (r) => r.acceptance ?? -1, align: "end" },
          { key: "d", label: t("Decided"), render: (r) => <span className="mx-num">{r.decided}</span>, sort: (r) => r.decided, align: "end" },
        ]}
        rows={m.rules}
        rowKey={(r) => r.check_id}
        label={t("Fix quality per rule")}
      />
    </Card>
  );
}
