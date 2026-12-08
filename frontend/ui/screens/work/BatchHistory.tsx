"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { getBatch } from "@/lib/api/v2/batches";
import { useBatchEvents } from "@/lib/v2/approvals-queries";
import { trailOf } from "@/lib/v2/batches";
import { displayKey } from "@/lib/v2/work";
import { whole } from "@/lib/v2/format";
import { formatDate } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { Card, EmptyState, ErrorState, Field, Select, Skeleton, Timeline } from "@/ui/kit";

/** Most entries drawn at once; pick one item to see all of its history. */
const CAP = 50;

/**
 * Per-value audit trail of one batch: who changed which value, from what to what, and when.
 * Value changes come per item; the batch steps (drafted, approved, exported) sit between them.
 */
export function BatchHistory({ batchId, itemId }: { batchId: string; itemId?: string }) {
  const fx = useFixture();
  const events = useBatchEvents(batchId);
  const items = useQuery({ queryKey: ["v2", "batch", fx, batchId], queryFn: () => getBatch(batchId) });
  const [pick, setPick] = useState(itemId ?? "");
  if (events.isLoading) return <Skeleton lines={3} label={t("Loading the history")} />;
  if (events.isError) return <ErrorState heading={t("The history could not be loaded")} retryLabel={t("Try again")} onRetry={() => void events.refetch()} />;
  const byId = new Map((items.data?.items ?? []).map((i) => [i.id, i]));
  const label = (id: string) => {
    const i = byId.get(id);
    return i ? `${displayKey(i.record_key)} ${i.field ?? i.check_id}` : id;
  };
  const all = events.data?.items ?? [];
  const isChange = (e: (typeof all)[number]) => e.item_id != null && e.action === "proposed" && (e.from_value != null || e.to_value != null);
  const changes = all.filter(isChange).filter((e) => !pick || e.item_id === pick);
  const steps = pick ? [] : trailOf(all.filter((e) => !isChange(e)));
  const rows: { id: string; sort: string; at: string; title: string; note?: string }[] = [
    ...changes.map((e, n) => ({
      id: `c${n}`,
      sort: e.created_at,
      at: formatDate(e.created_at, "datetime"),
      title: t("{who} changed {item}", { who: e.user_label ?? t("Someone"), item: label(e.item_id) }),
      note: t("From {from} to {to}", { from: e.from_value ?? t("blank"), to: e.to_value ?? t("blank") }),
    })),
    ...steps.map((s) => ({
      id: s.key,
      sort: s.at,
      at: formatDate(s.at, "datetime"),
      title: s.user ? t("{step} by {who}", { step: s.word, who: s.user }) : s.word,
      note: s.records > 1 ? t("{n} records", { n: whole(s.records) }) : s.note ?? undefined,
    })),
  ].sort((a, b) => b.sort.localeCompare(a.sort));
  const changed = [...new Set(all.filter(isChange).map((e) => e.item_id))];
  return (
    <Card title={t("History")} sub={t("Who changed which value, from what to what, and when")}>
      {changed.length > 1 ? (
        <Field label={t("Item")}>
          <Select value={pick} onChange={(e) => setPick(e.target.value)}
            options={[{ value: "", label: t("All items") }, ...changed.map((id) => ({ value: id, label: label(id) }))]} />
        </Field>
      ) : null}
      {rows.length ? (
        <>
          <Timeline label={t("History")} events={rows.slice(0, CAP)} />
          {rows.length > CAP ? <p className="mx-muted">{t("Showing the latest {n} of {total}. Pick an item to see all of its history.", { n: CAP, total: whole(rows.length) })}</p> : null}
        </>
      ) : <EmptyState heading={t("No changes yet")} body={t("A change appears here once someone proposes or edits a value.")} />}
    </Card>
  );
}
