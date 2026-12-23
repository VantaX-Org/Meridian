"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { dismissDedup, getDedupCandidates, getDedupCandidatesFor, mergeDedup, previewDedup, type DedupCandidate, type MergeHandover } from "@/lib/api/v2/cleaning";
import { errorSentence } from "@/lib/api/v2/client";
import { t } from "@/lib/v2/i18n";
import { Button, Card, Confirm, DataTable, EmptyState, Field, FieldChip, Select, Skeleton, Stepper, ErrorState, Textarea, useToast } from "@/ui/kit";
import { Gate, refreshV2, useQ } from "@/ui/screens/people/common";
import { useCan } from "@/ui/screens/admin/common";
import { ObjChip } from "./ObjChip";
import { fieldText } from "./shared";
import { splitKey } from "@/lib/v2/work";
import { useEvidenceSystem } from "@/lib/v2/evidence";
import { OpenDocuments } from "./OpenDocuments";
import { HeldMerge } from "./MergeRequests";

const STEPS = ["candidates", "preview", "merge", "done"] as const;

/** The pending pairs of one object type that hold this record (bare key or any value of a TABLE=value key). */
export async function candidatesOf(objectType: string, recordKey: string): Promise<{ items: DedupCandidate[]; total: number }> {
  const d = await getDedupCandidatesFor(objectType);
  const keys = new Set([recordKey, ...splitKey(recordKey).map((p) => p.value)]);
  const items = d.items.filter((c) => keys.has(c.record_key_a) || keys.has(c.record_key_b));
  return { items, total: items.length };
}

/** The reason Meridian suggests from the match evidence, so the steward only edits it: "Same Name, Tax number (95% match)". */
export function suggestedReason(c: DedupCandidate): string {
  const fields = Object.keys(c.match_fields ?? {}).map((f) => fieldText(f) || f);
  return fields.length
    ? t("Same {fields} ({score}% match)", { fields: fields.join(", "), score: c.match_score })
    : t("{score}% match by {method}", { score: c.match_score, method: c.match_method ?? t("the matcher") });
}

/**
 * Duplicate pairs: pick a pair, compare both records side by side with the merged result, name the survivor, confirm,
 * merge. With objectType and recordKey it lists only the pairs that hold that record (the record screen).
 */
export function Dedup({ objectType, recordKey }: { objectType?: string; recordKey?: string } = {}) {
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan();
  const canMerge = can("approve");
  const [cand, setCand] = useState<DedupCandidate | null>(null);
  const [survivor, setSurvivor] = useState("");
  const [reason, setReason] = useState("");
  const [ask, setAsk] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const [kept, setKept] = useState(false);
  const [handover, setHandover] = useState<MergeHandover | null>(null);
  const [askKeep, setAskKeep] = useState(false);
  const [held, setHeld] = useState<{ id: string | null } | null>(null);
  const systemId = useEvidenceSystem();
  const list = useQ(["dedup", objectType ?? "", recordKey ?? ""], () => (objectType && recordKey ? candidatesOf(objectType, recordKey) : getDedupCandidates()));
  const prev = useQ(["dedup-preview", cand?.id], () => previewDedup(cand as DedupCandidate), !!cand);
  const merge = useMutation({
    mutationFn: () => mergeDedup((cand as DedupCandidate).id, survivor, reason.trim()),
    onSuccess: (r) => {
      setAsk(false); void refreshV2(qc);
      if (r.pending_approval) { setHeld({ id: r.request_id ?? null }); return; }
      setDone(survivor); setHandover(r.handover ?? null);
    },
    onError: (e) => { setAsk(false); toast(errorSentence(e, t("The merge did not work. Try again.")), "bad"); },
  });
  const keep = useMutation({
    mutationFn: () => dismissDedup((cand as DedupCandidate).id, reason.trim()),
    onSuccess: () => { setAskKeep(false); setKept(true); void refreshV2(qc); },
    onError: (e) => { setAskKeep(false); toast(errorSentence(e, t("The decision was not saved. Try again.")), "bad"); },
  });
  const pick = (c: DedupCandidate) => { setCand(c); setSurvivor(c.record_key_a); setReason(suggestedReason(c)); };
  const reset = () => { setCand(null); setSurvivor(""); setReason(""); setDone(null); setKept(false); setHandover(null); setHeld(null); };
  const step = done || kept || held ? 3 : !cand ? 0 : ask ? 2 : 1;
  const other = cand ? (survivor === cand.record_key_a ? cand.record_key_b : cand.record_key_a) : "";
  const rows = Object.entries(prev.data?.merge_preview ?? {});
  const changed = rows.filter(([, v]) => v.survivor !== (survivor === cand?.record_key_b ? v.b : v.a)).length;
  const reasonGiven = reason.trim().length > 0;
  const why = !canMerge ? t("You need the approve permission to decide on duplicates.") : !survivor ? t("Choose which record survives.") : !reasonGiven ? t("Give a reason for the decision.") : "";

  return (
    <Card title={recordKey ? t("Duplicates of this record") : t("Duplicates")} sub={t("Pairs the cleaning engine found to be the same record. A merge keeps one record and folds the other into it.")}>
      <div className="mx-col">
        <Stepper label={t("Merge steps")} current={step} steps={STEPS.map((id) => ({ id, label: id === "candidates" ? t("Candidates") : id === "preview" ? t("Preview") : id === "merge" ? t("Merge") : t("Done") }))} />
        {held ? (
          <>
            <HeldMerge requestId={held.id} />
            <Button onClick={reset}>{t("Back to candidates")}</Button>
          </>
        ) : kept && cand ? (
          <>
            <p role="status">{t("Kept apart. {a} and {b} stay separate records and are not proposed as duplicates again.", { a: cand.record_key_a, b: cand.record_key_b })}</p>
            <Button onClick={reset}>{t("Back to candidates")}</Button>
          </>
        ) : done ? (
          <>
            <p role="status">{t("Merged. Record {key} is kept and {other} is folded into it.", { key: done, other })}</p>
            {handover && (handover.issues_closed > 0 || handover.fixes_carried > 0) ? (
              <p data-testid="merge-handover">{t("{n} open issues of {other} closed; {m} fixes carried to {key} as a draft batch for approval.", { n: handover.issues_closed, m: handover.fixes_carried, other, key: done })}</p>
            ) : null}
            <Button onClick={reset}>{t("Back to candidates")}</Button>
          </>
        ) : !cand ? (
          <Gate q={list} label={t("Loading the pairs")}>
            {(d) => d.items.length === 0 ? <EmptyState heading={t("No duplicate is waiting")} body={t("New pairs appear after the next run.")} /> : (
              <DataTable<DedupCandidate> label={t("Duplicate pairs")} rows={d.items} rowKey={(c) => c.id} onSelect={pick}
                columns={[
                  { key: "o", label: t("Object"), render: (c) => <ObjChip code={c.object_type} /> },
                  { key: "a", label: t("Record A"), render: (c) => c.record_key_a },
                  { key: "b", label: t("Record B"), render: (c) => c.record_key_b },
                  { key: "s", label: t("Match"), render: (c) => `${c.match_score}%`, sort: (c) => c.match_score, align: "end" },
                  { key: "m", label: t("Method"), render: (c) => c.match_method ?? "" },
                ]} />
            )}
          </Gate>
        ) : prev.isPending ? <Skeleton lines={5} label={t("Loading the preview")} /> : prev.isError ? (
          <ErrorState heading={t("The preview could not be loaded")} retryLabel={t("Try again")} onRetry={() => void prev.refetch()} />
        ) : (
          <>
            <DataTable label={t("Merged record")} rows={rows} rowKey={([f]) => f}
              columns={[
                { key: "f", label: t("Field"), render: ([f]) => <FieldChip code={f} description={fieldText(f)} /> },
                { key: "a", label: t("Record A"), render: ([, v]) => v.a },
                { key: "b", label: t("Record B"), render: ([, v]) => v.b },
                { key: "s", label: t("After the merge"), render: ([, v]) => v.survivor },
              ]} />
            {systemId ? (
              <section className="mx-section" aria-label={t("Open documents of the record merged away")}>
                <p className="mx-cap">{t("Open documents of {key}, the record merged away", { key: other })}</p>
                <OpenDocuments key={other} source={{ kind: "record", systemId, module: cand.object_type, recordKey: other }} />
              </section>
            ) : null}
            <Field label={t("Record that survives")}>
              <Select value={survivor} onChange={(e) => setSurvivor(e.target.value)} options={[{ value: cand.record_key_a, label: t("A {key}", { key: cand.record_key_a }) }, { value: cand.record_key_b, label: t("B {key}", { key: cand.record_key_b }) }]} />
            </Field>
            <Field label={t("Reason for your decision")} hint={t("Suggested from the match evidence. Edit it if needed. It is kept in the audit trail.")}><Textarea value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
            {why ? <p className="mx-muted" role="status">{why}</p> : null}
            <div className="mx-head-actions">
              <Button variant="primary" disabled={!!why} title={why || t("Keep the surviving record and fold the other into it.")} onClick={() => setAsk(true)}>{t("Merge these records")}</Button>
              <Button disabled={!canMerge || !reasonGiven} title={!canMerge || !reasonGiven ? why : t("These are different records. Keep both and stop proposing this pair.")} onClick={() => setAskKeep(true)}>{t("Not a duplicate")}</Button>
              <Button variant="ghost" onClick={reset}>{t("Choose another pair")}</Button>
            </div>
          </>
        )}
      </div>
      <Confirm open={ask} danger title={t("Merge the records")} confirmLabel={t("Merge")} cancelLabel={t("Cancel")} onCancel={() => setAsk(false)} onConfirm={() => merge.mutate()}>
        <p>{t("Record {other} is folded into {key}. 1 record is merged away and {n} fields of the survivor change.", { other, key: survivor, n: changed })}</p>
      </Confirm>
      <Confirm open={askKeep} title={t("Keep both records")} confirmLabel={t("Not a duplicate")} cancelLabel={t("Cancel")} onCancel={() => setAskKeep(false)} onConfirm={() => keep.mutate()}>
        <p>{t("{a} and {b} stay separate. Later runs will not propose this pair again.", { a: cand?.record_key_a ?? "", b: cand?.record_key_b ?? "" })}</p>
      </Confirm>
    </Card>
  );
}
