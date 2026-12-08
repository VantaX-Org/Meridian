"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getBatchDiff, patchItem } from "@/lib/api/remediation";
import { useFixture } from "@/lib/api/v2/fixture";
import { policyBlocks, type PolicyBlock } from "@/lib/api/v2/step10";
import { getBatch } from "@/lib/api/v2/batches";
import { postApproveBatch, postSendBack } from "@/lib/api/v2/work";
import { roleReason, useCan } from "@/lib/permissions";
import { useBatches } from "@/lib/v2/approvals-queries";
import { approveBlock, BATCH_STATUS_LABEL } from "@/lib/v2/batches";
import { isDenied } from "@/lib/v2/denied";
import { whole } from "@/lib/v2/format";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Button, Confirm, DeniedState, EmptyState, ErrorState, Field, FieldChip, Input, Skeleton, useToast } from "@/ui/kit";
import { PolicyBlocked } from "@/ui/screens/requests/RequestScreen";
import { fieldText, useDo } from "@/ui/screens/work/shared";
import "./mobile.css";

/** Phone approval: each changed record as a before and after card with the proposed value editable, and one Approve button pinned at the bottom. */
export function MobileApprove({ batch }: { batch: string }) {
  useInterfaceLang();
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const run = useDo();
  const can = useCan();
  const list = useBatches();
  const diff = useQuery({ queryKey: ["v2", "mobile-approve", fx, batch, "diff"], queryFn: () => getBatchDiff(batch), retry: false });
  const detail = useQuery({ queryKey: ["v2", "mobile-approve", fx, batch, "items"], queryFn: () => getBatch(batch), retry: false });
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [ask, setAsk] = useState<"approve" | "back" | null>(null);
  const [note, setNote] = useState("");
  const [blocked, setBlocked] = useState<PolicyBlock[]>([]);

  const err = diff.error ?? detail.error;
  if (isDenied(err)) return <DeniedState />;
  if (diff.isLoading || detail.isLoading || list.isLoading) return <Skeleton lines={6} label={t("Loading the batch")} />;
  if (err) return <ErrorState heading={t("The batch could not be loaded")} retryLabel={t("Try again")} onRetry={() => { void diff.refetch(); void detail.refetch(); }} />;
  const row = list.rows.find((b) => b.id === batch || b.label === batch);
  const items = detail.data?.items ?? [];
  const records = diff.data?.records ?? [];
  if (!row && !items.length) return <EmptyState heading={t("This batch was not found")} body={t("It may have been approved already, or the link is old.")} action={<Button href="/approvals" title={t("Open approvals")}>{t("Open approvals")}</Button>} />;

  const itemOf = (key: string, field: string) => items.find((i) => i.record_key === key && i.field === field);
  const block = row ? approveBlock(row, { approve: can("approve") }, null) : null;
  const saveEdit = async (key: string, field: string) => {
    const it = itemOf(key, field);
    const v = edits[`${key}/${field}`];
    if (!it || v === undefined) return;
    try { await patchItem(batch, it.id, v); void qc.invalidateQueries({ queryKey: ["v2"] }); toast(t("The value is saved."), "good"); } catch { toast(t("The change was not saved."), "bad"); }
  };
  const approve = () => { setAsk(null); void run(async () => { try { const r = await postApproveBatch(batch, false); setBlocked([]); return r; } catch (e) { setBlocked(policyBlocks(e)); throw e; } }, () => t("The batch is approved.")); };
  const back = () => { if (!note.trim()) return; setAsk(null); void run(() => postSendBack(batch, note.trim()), () => t("The batch is sent back.")); setNote(""); };

  return (
    <div className="mx-m" data-testid="mobile-approve">
      <section className="mx-m-card" aria-label={t("Batch")}>
        <h1 className="mx-m-title">{row ? `${row.label} ${row.name}` : batch}</h1>
        {row ? <p className="mx-muted">{BATCH_STATUS_LABEL[row.status]}. {t("{n} records, built by {who}", { n: whole(row.records), who: row.owner ?? "" })}</p> : null}
      </section>
      {blocked.length ? <PolicyBlocked blocks={blocked} sub={t("Fix the failing rules, then approve again.")} /> : null}
      {records.length === 0 ? <EmptyState heading={t("No changes in this batch")} body={t("Nothing is waiting for a decision.")} /> : records.map((r) => (
        <section key={r.record_key} className="mx-m-card" aria-label={r.record_key}>
          <h2 className="mx-m-title"><code className="mx-code">{r.record_key}</code></h2>
          {r.changes.map((c) => {
            const k = `${r.record_key}/${c.field}`;
            const it = itemOf(r.record_key, c.field);
            return (
              <div key={k} className="mx-m-ba">
                <FieldChip code={c.field} description={fieldText(c.field)} />
                <dl className="mx-m-ba">
                  <dt>{t("Before")}</dt><dd>{c.before ?? t("Blank")}</dd>
                </dl>
                <Field label={t("After")} hint={c.rule}>
                  <Input value={edits[k] ?? c.after ?? ""} title={t("The value that will be written")} onChange={(e) => setEdits({ ...edits, [k]: e.target.value })} />
                </Field>
                {edits[k] !== undefined && edits[k] !== (c.after ?? "") ? <Button variant="secondary" title={it ? t("Save the changed value") : t("This change has no batch item to save to.")} disabled={!it} onClick={() => void saveEdit(r.record_key, c.field)}>{t("Save this value")}</Button> : null}
              </div>
            );
          })}
        </section>
      ))}
      <div className="mx-m-bar">
        {block ? <p className="mx-muted">{block}</p> : null}
        <Button variant="primary" size="xl" title={block ?? t("Approve every change in this batch")} disabled={!!block} onClick={() => setAsk("approve")}>{t("Approve")}</Button>
        <Button variant="secondary" title={can("approve") ? t("Send the batch back with a reason") : roleReason("approve")} disabled={!can("approve")} onClick={() => setAsk("back")}>{t("Send back")}</Button>
      </div>
      <Confirm open={ask === "approve"} title={t("Approve this batch?")} confirmLabel={t("Approve")} cancelLabel={t("Cancel")} onCancel={() => setAsk(null)} onConfirm={approve}>
        <p>{t("{n} records are approved to load.", { n: whole(records.length) })}</p>
      </Confirm>
      <Confirm open={ask === "back"} title={t("Send this batch back?")} confirmLabel={t("Send back")} cancelLabel={t("Cancel")} danger onCancel={() => setAsk(null)} onConfirm={back}>
        <Field label={t("Reason")}><Input value={note} title={t("Why the batch goes back")} onChange={(e) => setNote(e.target.value)} /></Field>
        {note.trim() ? null : <p className="mx-muted" role="status">{t("A reason is required.")}</p>}
      </Confirm>
    </div>
  );
}
