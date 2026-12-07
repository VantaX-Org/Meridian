"use client";

/** Paired run (p12): per rule, records newly failing, fixed and still failing between two runs, with a drill to the record keys.
 *  GET /versions/compare/records and /versions/compare/records/{check_id}. */
import { useState } from "react";
import type { CompareRecordsCheck, RecordChange } from "@/lib/api/v2/run-ops";
import { whole } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { moduleText } from "@/lib/v2/labels";
import { useCompareRecordKeys, useCompareRecords } from "@/lib/v2/runs-queries";
import { useRuleText } from "@/lib/v2/sys-queries";
import { Button, Card, Chip, DataTable, EmptyState, ErrorState, FieldChip, Skeleton, StatTile } from "@/ui/kit";

const PAGE = 50;
const KINDS: RecordChange[] = ["new", "resolved", "persisting"];
const kindText = (c: RecordChange) => ({ new: t("Newly failing"), resolved: t("Fixed"), persisting: t("Still failing") })[c];

export function CompareRecordsCard({ v2, v1 }: { v2: string; v1: string }) {
  const q = useCompareRecords(v2, v1);
  const ruleText = useRuleText();
  const [pick, setPick] = useState<string | null>(null);
  if (q.isPending) return <Card title={t("Record changes by rule")}><Skeleton lines={5} label={t("Loading the record changes")} /></Card>;
  if (q.isError || !q.data) return <Card title={t("Record changes by rule")}><ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /></Card>;
  const d = q.data;
  const sel = d.checks.find((c) => c.check_id === pick) ?? null;
  return (
    <Card title={t("Record changes by rule")} sub={t("Records compared by key, first run to second. Pick a rule to list its record keys.")}>
      <dl className="mx-tiles">{KINDS.map((k) => <StatTile key={k} label={kindText(k)} value={whole(d.totals[k] ?? 0)} note={t("Records, comparable rules only")} />)}</dl>
      {d.checks.length === 0 ? <EmptyState heading={t("No rules changed")} body={t("No rule has records to compare between these runs.")} /> : (
        <DataTable<CompareRecordsCheck> label={t("Record changes by rule")} rows={d.checks} rowKey={(c) => c.check_id} height={320}
          columns={[
            { key: "rule", label: t("Rule"), render: (c) => <FieldChip code={c.check_id} description={ruleText(c.check_id) || moduleText(c.module)} /> },
            { key: "new", label: t("Newly failing"), align: "end", sort: (c) => c.new, render: (c) => whole(c.new) },
            { key: "resolved", label: t("Fixed"), align: "end", sort: (c) => c.resolved, render: (c) => whole(c.resolved) },
            { key: "persisting", label: t("Still failing"), align: "end", sort: (c) => c.persisting, render: (c) => whole(c.persisting) },
            { key: "comparable", label: t("Comparable"), render: (c) => c.comparable ? t("Yes") : t("No, records were not kept for one run") },
            { key: "open", label: "", render: (c) => <Button variant="secondary" title={t("List the record keys of {rule}", { rule: c.check_id })} onClick={() => setPick(c.check_id)}>{t("Show records")}</Button> },
          ]} />
      )}
      {sel ? <RecordKeys check={sel} v2={v2} v1={v1} /> : null}
    </Card>
  );
}

function RecordKeys({ check, v2, v1 }: { check: CompareRecordsCheck; v2: string; v1: string }) {
  const first = KINDS.find((k) => check[k] > 0) ?? "new";
  const [change, setChange] = useState<RecordChange>(first);
  const [offset, setOffset] = useState(0);
  const q = useCompareRecordKeys(check.check_id, { v2, v1, change, limit: PAGE, offset });
  const keys = q.data?.record_keys ?? [];
  const total = check[change];
  return (
    <div className="mx-col">
      <div className="rn-filters">
        {KINDS.map((k) => <Chip key={k} selected={change === k} count={check[k]} onClick={() => { setChange(k); setOffset(0); }}>{kindText(k)}</Chip>)}
      </div>
      {!check.comparable ? <EmptyState heading={t("Not comparable")} body={t("Record keys were not kept for one of the runs, so this rule has no record list.")} />
        : q.isPending ? <Skeleton lines={4} label={t("Loading the record keys")} />
        : q.isError ? <ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : keys.length === 0 ? <EmptyState heading={t("No records here")} body={t("Nothing changed for this choice.")} />
        : (
          <>
            <DataTable<{ key: string }> label={t("Record keys of {rule}", { rule: check.check_id })} rows={keys.map((k) => ({ key: k }))} rowKey={(r) => r.key} height={240}
              columns={[{ key: "key", label: t("Record"), render: (r) => <code className="mx-code">{r.key}</code> }]} />
            <span className="rn-row-actions">
              <Button variant="secondary" disabled={offset === 0} title={t("Show the previous {n} records", { n: PAGE })} onClick={() => setOffset(Math.max(0, offset - PAGE))}>{t("Previous")}</Button>
              <span>{t("{from} to {to} of {total}", { from: whole(offset + 1), to: whole(offset + keys.length), total: whole(total) })}</span>
              <Button variant="secondary" disabled={offset + PAGE >= total} title={t("Show the next {n} records", { n: PAGE })} onClick={() => setOffset(offset + PAGE)}>{t("Next")}</Button>
            </span>
          </>
        )}
    </div>
  );
}
