"use client";

/**
 * Reviews that teach the rules (active learning): records chosen because a rule has too few decisions to be rated, sits close
 * to the agreed floor, or lacks reviews for one kind of record. A steward judges them real or not an issue; each answer
 * makes the rule's measured precision firmer. The URL parameter `teach=<check_id>` preselects one rule, `all` shows every rule.
 */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getReviewQueue, getReviewQueueSummary, postQueueVerdict, type QueueItem, type QueueReason } from "@/lib/api/v2/rule-precision";
import { postDecide } from "@/lib/api/v2/work";
import { errorSentence } from "@/lib/api/v2/client";
import { roleReason, useCan } from "@/lib/permissions";
import { useUrlParam } from "@/lib/v2/hooks";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { labelText } from "@/lib/v2/labels";
import { describeField } from "@/lib/v2/sap-fields";
import { Button, Card, Chip, Confirm, DataTable, EmptyState, ErrorState, Field, FieldChip, Input, Skeleton, useSheet, useToast } from "@/ui/kit";
import { refreshV2, useQ } from "../people/common";

const why = (r: QueueItem): string =>
  ({ unrated: t("Rule not rated yet"), near_floor: t("Close to the floor"), stratum: t("Few reviews for {stratum}", { stratum: r.stratum ?? "" }), recheck: t("Advisory rule being rechecked") } as Record<QueueReason, string>)[r.reason];

type Ask = { kind: "not_an_issue" | "skip"; ids: string[] } | null;

export function TeachQueue() {
  useInterfaceLang();
  const can = useCan();
  const sheet = useSheet();
  const qc = useQueryClient();
  const toast = useToast();
  const [teach] = useUrlParam<string>("teach", "");
  const [mine, setMine] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const [ask, setAsk] = useState<Ask>(null);
  const [note, setNote] = useState("");
  const [needNote, setNeedNote] = useState(false);
  const rule = teach && teach !== "all" ? teach : undefined;
  const list = useQ(["review-queue", rule ?? "all", mine], () => getReviewQueue({ mine: mine || undefined, check_id: rule, limit: 500 }));
  const sum = useQ(["review-queue-summary"], getReviewQueueSummary);
  const items = list.data?.items ?? [];
  const permit = can("steward") || can("approve") || can("analyse");

  const done = (updated: number, skipped: number) => {
    void refreshV2(qc); void qc.invalidateQueries({ queryKey: ["v2"] }); setPicked([]);
    toast(skipped ? t("{n} updated, {m} skipped", { n: updated, m: skipped }) : t("{n, plural, one {# record judged} other {# records judged}}", { n: updated }), updated ? "good" : "info");
  };
  const fail = (e: unknown) => toast(errorSentence(e, t("The change was not saved.")), "bad");
  const real = useMutation({ mutationFn: (ids: string[]) => postQueueVerdict(ids, "real"), onSuccess: (r) => done(r.updated, r.skipped.length), onError: fail });
  const skip = useMutation({ mutationFn: (v: { ids: string[]; note: string }) => postQueueVerdict(v.ids, "skip", v.note), onSuccess: (r) => done(r.updated, r.skipped.length), onError: fail });
  // "Not an issue" is the existing decide call, as it is on every other screen; it reads each record's own run.
  const reject = useMutation({
    mutationFn: async (v: { ids: string[]; note: string }) => {
      const rows = items.filter((i) => v.ids.includes(i.id));
      return postDecide(rows.map((r) => ({ module: r.module, record_key: r.record_key, check_id: r.check_id, action: "not_an_issue" as const, note: v.note })));
    },
    onSuccess: (r) => done(r.updated, 0), onError: fail,
  });
  const busy = real.isPending || skip.isPending || reject.isPending;
  const close = () => { setAsk(null); setNote(""); setNeedNote(false); };
  const go = () => {
    if (!ask) return;
    if (!note.trim()) { setNeedNote(true); return; }
    const a = ask;
    if (a.kind === "skip") skip.mutate({ ids: a.ids, note: note.trim() }); else reject.mutate({ ids: a.ids, note: note.trim() });
    close();
  };

  const body = list.isPending ? <Skeleton lines={5} label={t("Loading records to judge")} />
    : list.isError || !list.data ? <ErrorState heading={t("The records to judge could not be loaded")} retryLabel={t("Try again")} onRetry={() => void list.refetch()} />
    : items.length === 0 ? <EmptyState heading={t("No record needs judging")} body={t("When a rule needs a few more decisions to be rated, the records to judge show here.")} />
    : (
      <DataTable<QueueItem> label={t("Records to judge")} rows={items} rowKey={(r) => r.id} height={360} selection="multi" selectedKeys={picked} onSelectedKeys={setPicked}
        bulkBar={(keys) => keys.length ? (
          <>
            <Button variant="primary" disabled={!permit || busy} title={permit ? t("The rule found a real issue here") : roleReason("approve")} onClick={() => real.mutate(keys)}>{t("Real issue")}</Button>
            <Button variant="secondary" disabled={!permit || busy} title={permit ? t("The rule was wrong about these records") : roleReason("approve")} onClick={() => setAsk({ kind: "not_an_issue", ids: keys })}>{t("Not an issue")}</Button>
            <Button variant="ghost" disabled={!permit || busy} title={permit ? t("Leave these records out of the rule's rating") : roleReason("approve")} onClick={() => setAsk({ kind: "skip", ids: keys })}>{t("Cannot judge")}</Button>
          </>
        ) : null}
        columns={[
          { key: "rule", label: t("Rule"), sort: (r) => r.check_id, render: (r) => <FieldChip code={r.check_id} description={r.rule_message ?? ""} /> },
          { key: "obj", label: t("Object"), sort: (r) => r.module, render: (r) => labelText(r.module) },
          { key: "rec", label: t("Record"), sort: (r) => r.record_key, render: (r) => <code className="mx-code">{r.record_key}</code> },
          { key: "why", label: t("Why it was chosen"), sort: (r) => r.reason, render: why },
          { key: "val", label: t("Judged values"), render: (r) => <span className="mx-fieldchips">{Object.entries(r.field_values ?? {}).map(([f, v]) => <span key={f}><FieldChip code={f} description={describeField(f) ?? undefined} /> {v ?? t("Blank")}</span>)}</span> },
          { key: "fix", label: "", render: (r) => <Button variant="ghost" title={t("Open the record to fix it")} onClick={() => sheet.open("record", { module: r.module, recordKey: r.record_key })}>{t("Fix it")}</Button> },
        ]} />
    );

  return (
    <Card title={t("Reviews that teach the rules")}
      sub={sum.data ? t("{n} records to judge across {m} rules", { n: sum.data.pending, m: sum.data.rules }) : t("Records chosen to make rule precision firmer")}
      action={<span className="mx-chips"><Chip selected={mine} onClick={() => { setMine(!mine); setPicked([]); }} count={sum.data?.mine}>{t("Mine")}</Chip></span>}>
      <span id="q-teach" />
      {body}
      <Confirm open={ask !== null} title={ask?.kind === "not_an_issue" ? t("Mark {n, plural, one {# record} other {# records}} as not an issue?", { n: ask.ids.length }) : t("Leave {n, plural, one {# record} other {# records}} out?", { n: ask?.ids.length ?? 0 })}
        confirmLabel={ask?.kind === "not_an_issue" ? t("Not an issue") : t("Cannot judge")} cancelLabel={t("Cancel")} onCancel={close} onConfirm={go}>
        <Field label={t("Reason")}><Input value={note} onChange={(e) => { setNote(e.target.value); setNeedNote(false); }} /></Field>
        {needNote ? <p role="alert" className="mx-muted">{t("Give a reason.")}</p> : null}
      </Confirm>
    </Card>
  );
}
