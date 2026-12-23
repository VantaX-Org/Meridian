"use client";

/** Every decision made on one record, from the ledger, oldest first; and the banner a record shows while a review is open on it. */
import { getDecisionReviews, getLedgerTrail, type LedgerRow } from "@/lib/api/v2/ledger";
import { formatDate } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { Button, EmptyState, ErrorState, Skeleton, Timeline, useSheet } from "@/ui/kit";
import type { TimelineEvent } from "@/ui/kit/Timeline";
import { useQ } from "../people/common";
import { changeText, decisionWords } from "./decisionText";

const isFix = (r: LedgerRow) => r.decision === "accept" || r.decision === "fix_value";

function entry(r: LedgerRow): TimelineEvent {
  const who = r.approver_label ? t("{who}, approved by {approver}", { who: r.actor_label, approver: r.approver_label }) : r.actor_label;
  return {
    id: String(r.seq),
    at: formatDate(r.decided_at, "datetime"),
    title: <>{decisionWords(r)}{" "}{r.anchored ? null : <span className="mx-muted" title={t("Made before values were tracked. It is tied to the record's values at the next run.")}>{t("Not tied to values")}</span>}</>,
    note: <>{who}{isFix(r) && r.field ? <>{". "}{r.field}{": "}{r.value_before ?? t("Blank")}{` ${t("to")} `}{r.value_after ?? t("Blank")}</> : null}{r.note ? <>{". "}{r.note}</> : null}</>,
  };
}

export function DecisionTrail({ module, recordKey }: { module: string; recordKey: string }) {
  const q = useQ(["ledger-trail", module, recordKey], () => getLedgerTrail(module, recordKey));
  return (
    <section className="mx-section" aria-label={t("Decisions on this record")}>
      <p className="mx-cap">{t("Decisions on this record")}</p>
      {q.isPending ? <Skeleton lines={3} label={t("Loading the decisions")} />
        : q.isError || !q.data ? <ErrorState heading={t("The decisions could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : q.data.items.length === 0 ? <EmptyState heading={t("No decision on this record yet")} />
        : <Timeline label={t("Decisions on this record")} events={q.data.items.map((r) => entry(r))} />}
    </section>
  );
}

/** Shown at the top of a record while a decision on it waits for a second look. Silent when there is none. */
export function ReviewBanner({ module, recordKey }: { module: string; recordKey: string }) {
  const sheet = useSheet();
  const q = useQ(["decision-reviews-record", module], () => getDecisionReviews({ module, limit: 500 }));
  if (q.isPending) return null;
  if (q.isError) return <p className="mx-muted" role="status">{t("Open reviews could not be checked.")} <Button variant="ghost" onClick={() => void q.refetch()}>{t("Try again")}</Button></p>;
  const r = q.data?.items.find((x) => x.record_key === recordKey);
  if (!r) return null;
  const text = r.kind === "source_edit"
    ? t("{change}, after this was signed off.", { change: changeText(r) })
    : t("The values this decision rested on changed in a new run: {fields}.", { fields: r.changed_fields.join(", ") });
  return (
    <div className="mx-banner" data-tone="warn" role="status">
      <p>{text}</p>
      <Button variant="secondary" onClick={() => sheet.open("decision-review", { review: r })}>{t("Review")}</Button>
    </div>
  );
}
