"use client";

/**
 * Decisions to review (carry-forward and the source edit guard): signed-off records whose values changed in a new run
 * or that someone edited in SAP after the decision. Two chips filter by kind, the URL parameter `review` preselects one,
 * a row opens the sheet with before and after, and a bulk bar keeps decisions or marks edits as not relevant.
 */
import { useState } from "react";
import { useRouter, usePathname, useSearchParams } from "next/navigation";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getDecisionReviews, getDecisionReviewSummary, postResolveReviews, type Review, type ReviewAction } from "@/lib/api/v2/ledger";
import { errorSentence } from "@/lib/api/v2/client";
import { formatDate } from "@/lib/format";
import { roleReason, useCan } from "@/lib/permissions";
import { useUrlParam } from "@/lib/v2/hooks";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { labelText } from "@/lib/v2/labels";
import { Button, Card, Chip, Confirm, EmptyState, ErrorState, Field, FieldChip, Input, Skeleton, useSheet, useToast, DataTable } from "@/ui/kit";
import { refreshV2, useQ } from "../people/common";
import { changeText, decisionWords } from "./decisionText";

const FILTERS = ["open", "input_changed", "source_edit"] as const;
type Filter = (typeof FILTERS)[number];

/** Resolves reviews and refreshes every v2 read. Resolves with the response, or null when the call failed (already toasted). */
export function useResolveReviews() {
  const qc = useQueryClient();
  const toast = useToast();
  const m = useMutation({ mutationFn: (v: { ids: string[]; action: ReviewAction; note: string }) => postResolveReviews(v.ids, v.action, v.note) });
  return {
    pending: m.isPending,
    resolve: async (ids: string[], action: ReviewAction, note: string) => {
      try {
        const r = await m.mutateAsync({ ids, action, note });
        void refreshV2(qc);
        toast(r.skipped.length ? t("{n} updated, {m} skipped", { n: r.updated, m: r.skipped.length }) : t("{n, plural, one {# decision updated} other {# decisions updated}}", { n: r.updated }), r.updated ? "good" : "info");
        return r;
      } catch (e) {
        toast(errorSentence(e, t("The change was not saved.")), "bad");
        return null;
      }
    },
  };
}

export function DecisionReviews() {
  useInterfaceLang();
  const can = useCan();
  const sheet = useSheet();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const run = params.get("run");
  const [review, setReview] = useUrlParam<Filter>("review", "open", FILTERS);
  const [mine, setMine] = useState(false);
  const [judged, setJudged] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const [ask, setAsk] = useState<ReviewAction | null>(null);
  const [note, setNote] = useState("");
  const [needNote, setNeedNote] = useState(false);
  const { resolve, pending } = useResolveReviews();
  const kind = review === "open" ? undefined : review;
  const list = useQ(["decision-reviews", kind ?? "all", mine, judged], () => getDecisionReviews({ kind, mine: mine || undefined, judged: judged || undefined, limit: 500 }));
  const sum = useQ(["decision-reviews-summary"], getDecisionReviewSummary);
  const flip = (k: Filter) => { setPicked([]); setReview(review === k ? "open" : k); };
  const close = () => { setAsk(null); setNote(""); setNeedNote(false); };
  const go = async () => {
    if (ask === "confirm" && !note.trim()) { setNeedNote(true); return; }
    const action = ask;
    if (!action) return;
    const r = await resolve(picked, action, note.trim());
    close();
    if (r) setPicked([]);
  };

  const items = (list.data?.items ?? []).filter((r) => !run || r.version_id === run);
  const total = run ? items.length : list.data?.total ?? 0;
  const allRuns = () => { const q = new URLSearchParams(params.toString()); q.delete("run"); setPicked([]); router.replace(`${pathname}${q.toString() ? `?${q}` : ""}`, { scroll: false }); };
  const shadow = sum.data && sum.data.shadow > 0 && sum.data.open.input_changed + sum.data.open.source_edit === 0 ? sum.data.shadow : 0;
  const permit = can("approve");
  const body = list.isPending ? <Skeleton lines={5} label={t("Loading decisions to review")} />
    : list.isError || !list.data ? <ErrorState heading={t("The decisions to review could not be loaded")} retryLabel={t("Try again")} onRetry={() => void list.refetch()} />
    : items.length === 0 ? (
      <>
        <EmptyState heading={t("No decision needs a second look")} body={t("When a signed-off record changes in SAP, or its values change in a new run, it shows here with what changed.")} action={run ? <Button variant="ghost" onClick={allRuns}>{t("Show every run")}</Button> : undefined} />
        {shadow > 0 ? <p className="mx-muted" role="status">{t("Carry-forward is in shadow mode. {n, plural, one {# decision would have been reopened} other {# decisions would have been reopened}} in the last run. An administrator can turn it on.", { n: shadow })}</p> : null}
      </>
    ) : (
      <DataTable<Review>
        label={t("Decisions to review")} rows={items} rowKey={(r) => r.id} height={360}
        selection="multi" selectedKeys={picked} onSelectedKeys={setPicked} onSelect={(r) => sheet.open("decision-review", { review: r })}
        bulkBar={(keys) => keys.length ? (
          <>
            <Button variant="primary" disabled={!permit || pending} title={permit ? t("Keep the signed-off decision on the picked records") : roleReason("approve")} onClick={() => setAsk("confirm")}>{t("Keep the decision")}</Button>
            <Button variant="secondary" disabled={!permit || pending} title={permit ? t("Mark the picked edits in SAP as not relevant. Only edits in SAP can be dismissed.") : roleReason("approve")} onClick={() => setAsk("dismiss")}>{t("Not relevant")}</Button>
          </>
        ) : null}
        columns={[
          { key: "obj", label: t("Object"), sort: (r) => r.module, render: (r) => <FieldChip code={r.module} description={labelText(r.module)} /> },
          { key: "rec", label: t("Record"), sort: (r) => r.record_key, render: (r) => <code className="mx-code">{r.record_key}</code> },
          { key: "rule", label: t("Rule"), sort: (r) => r.check_id, render: (r) => <FieldChip code={r.check_id} description={r.rule_message ?? ""} /> },
          { key: "dec", label: t("Decision"), render: (r) => <span className="mx-col"><span>{decisionWords(r)}</span><span className="mx-muted">{r.decided_by ? t("{who}, {date}", { who: r.decided_by, date: formatDate(r.decided_at, "date") }) : formatDate(r.decided_at, "date")}</span></span> },
          { key: "chg", label: t("What changed"), render: (r) => <span className="mx-col"><span>{changeText(r)}</span>{r.timing === "before_decision" ? <span className="mx-muted">{t("This record had already changed in SAP when the decision was made.")}</span> : null}</span> },
          { key: "run", label: t("Found in run"), render: (r) => (r.version_id ? <code className="mx-code">{r.version_id.slice(0, 8)}</code> : "") },
        ]}
      />
    );

  return (
    <Card title={t("Decisions to review")}
      sub={sum.data ? t("{n, plural, one {# decision needs a second look} other {# decisions need a second look}}", { n: sum.data.open.input_changed + sum.data.open.source_edit }) : t("Signed-off records that changed since the decision")}
      action={
        <span className="mx-chips">
          <Chip selected={review === "input_changed"} onClick={() => flip("input_changed")} count={sum.data?.open.input_changed}>{t("Values changed")}</Chip>
          <Chip selected={review === "source_edit"} onClick={() => flip("source_edit")} count={sum.data?.open.source_edit}>{t("Edited in SAP")}</Chip>
          <Chip selected={judged} onClick={() => { setJudged(!judged); setPicked([]); }}>{t("Judged field changed")}</Chip>
          <Chip selected={mine} onClick={() => { setMine(!mine); setPicked([]); }} count={sum.data?.mine}>{t("Mine")}</Chip>
        </span>
      }>
      <span id="q-review" />
      {body}
      {list.data && items.length > 0 ? <p className="mx-muted" role="status">{t("{n, plural, one {# decision} other {# decisions}} shown", { n: total })}{run ? <> <Button variant="ghost" onClick={allRuns}>{t("Show every run")}</Button></> : null}</p> : null}
      <Confirm open={ask !== null} title={ask === "confirm" ? t("Keep {n, plural, one {# decision} other {# decisions}}?", { n: picked.length }) : t("Mark {n, plural, one {# edit} other {# edits}} as not relevant?", { n: picked.length })}
        confirmLabel={ask === "confirm" ? t("Keep the decision") : t("Not relevant")} cancelLabel={t("Cancel")} onCancel={close} onConfirm={() => void go()}>
        <Field label={ask === "confirm" ? t("Reason") : t("Note (optional)")}>
          <Input value={note} onChange={(e) => { setNote(e.target.value); setNeedNote(false); }} />
        </Field>
        {needNote ? <p role="alert" className="mx-muted">{t("Give a reason to keep the decision.")}</p> : null}
      </Confirm>
    </Card>
  );
}
