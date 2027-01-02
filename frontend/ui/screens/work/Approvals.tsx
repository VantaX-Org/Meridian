"use client";

import { ApproveImpact } from "./ApproveImpact";
import { OpenDocuments } from "./OpenDocuments";
import { MergeRequests } from "./MergeRequests";
import { BatchHistory } from "./BatchHistory";
import { useState } from "react";
import { useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { postApproveBatch, postSendBack } from "@/lib/api/v2/work";
import { approveWriteback, cancelBatchRun, checkBatchWriteback, downloadBatchSheet, getBatch, getBatchDiff, getBatchRun, patchBatchItem, getPendingWritebacks, OPEN_RUN, reassignBatch, resumeBatchRun, retryFailedBatchRun, sendBatchWriteback, type BatchWritebackCheck, type PendingWriteback, type WritebackRun } from "@/lib/api/v2/batches";
import { productionRefusal } from "@/lib/api/v2/sys";
import { approveBlock, BATCH_STATUS_LABEL, sentLine, trailOf, type BatchRow } from "@/lib/v2/batches";
import { useAssignable, useBatchEvents, useBatches } from "@/lib/v2/approvals-queries";
import { whole } from "@/lib/v2/format";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Button, Card, Confirm, DataTable, EmptyState, ErrorState, Field, FieldChip, Input, PageHeader, Select, Sheet, Skeleton, StatTile, Tabs, useAletheiaScope, useStacked } from "@/ui/kit";
import { ObjChip } from "./ObjChip";
import { ExportPanel, isRefusal, RunRecords, SendRefusal } from "./BatchSend";
import { day, useDo, writebackOutcome } from "./shared";
import { displayKey } from "@/lib/v2/work";
import { useCrumbs, Flow } from "@/ui/screens/flow";
import { ProductionRefusal } from "@/ui/screens/systems/ProductionWrites";
import { policyBlocks, type PolicyBlock } from "@/lib/api/v2/step10";
import { PolicyBlocked } from "@/ui/screens/requests/RequestScreen";
import { useCan } from "@/ui/screens/admin/common";
import { describeField } from "@/lib/v2/sap-fields";
import { useRuleText } from "@/lib/v2/sys-queries";

function Trail({ id }: { id: string }) {
  const q = useBatchEvents(id);
  if (q.isLoading) return <Skeleton lines={3} label={t("Loading the trail")} />;
  const steps = trailOf(q.data?.items ?? []);
  if (!steps.length) return <EmptyState heading={t("No steps yet")} body={t("A step appears here once the batch is submitted.")} />;
  return (
    <ul className="mx-list">
      {steps.map((s) => (
        <li key={s.key}>
          <strong>{s.word}</strong> {s.user ?? ""} {day(s.at)}{s.records > 1 ? ` (${whole(s.records)})` : ""}{s.note ? `: ${s.note}` : ""}
        </li>
      ))}
    </ul>
  );
}

/** One proposed value of a draft batch, edited in place; blank sends the item back to manual. */
function ItemValue({ batch, id, value, editable }: { batch: string; id: string; value: string | null; editable: boolean }) {
  const run = useDo();
  const [v, setV] = useState(value ?? "");
  if (!editable) return <span>{value ?? t("No value yet")}</span>;
  const changed = v.trim() !== (value ?? "");
  return (
    <span className="mx-row">
      <Input aria-label={t("Proposed value")} value={v} placeholder={value ?? t("No value yet")} onChange={(e) => setV(e.target.value)} />
      <Button variant="ghost" disabled={!changed} title={t("Save this proposed value on the draft batch. Leave it blank to send the item back to manual.")}
        onClick={() => void run(() => patchBatchItem(batch, id, v.trim() || null), () => t("The proposed value is saved."))}>{t("Save")}</Button>
    </span>
  );
}

/** The batch's items (proposed values, editable while draft) and its before-and-after diff per record. */
function BatchContent({ b }: { b: BatchRow }) {
  const fx = useFixture();
  const can = useCan();
  const [tab, setTab] = useState("items");
  const editable = b.status === "draft" && can("apply");
  const rule = useRuleText();
  const items = useQuery({ queryKey: ["v2", "batch", fx, b.id], queryFn: () => getBatch(b.id) });
  const diff = useQuery({ queryKey: ["v2", "batch-diff", fx, b.id], queryFn: () => getBatchDiff(b.id), enabled: tab === "diff" });
  const changes = (diff.data?.records ?? []).flatMap((r) => r.changes.map((c) => ({ ...c, key: `${r.record_key}:${r.table}.${c.field}`, record: r.record_key, table: r.table })));
  return (
    <Card title={t("Changes in this batch")} sub={editable ? t("Edit a proposed value while the batch is a draft.") : undefined}>
      <Tabs idBase={`batch-${b.id}`} label={t("Changes in this batch")} value={tab} onChange={setTab}
        items={[{ id: "items", label: t("Items") }, { id: "diff", label: t("Before and after") }]} />
      <div role="tabpanel" id={`batch-${b.id}-panel-${tab}`} aria-labelledby={`batch-${b.id}-tab-${tab}`}>
        {tab === "items" ? (
          items.isLoading ? <Skeleton lines={4} label={t("Loading the items")} /> : items.isError ? <ErrorState heading={t("The items could not be loaded")} retryLabel={t("Try again")} onRetry={() => void items.refetch()} /> : (
            <DataTable id="batch-items" label={t("Items")} rows={items.data?.items ?? []} rowKey={(i) => i.id}
              columns={[
                { key: "k", label: t("Record"), render: (i) => <span className="mx-code">{displayKey(i.record_key)}</span>, sort: (i) => i.record_key },
                { key: "f", label: t("Field"), render: (i) => i.field ? <FieldChip code={i.field} description={describeField(i.field) ?? undefined} /> : null },
                { key: "r", label: t("Rule"), render: (i) => <FieldChip code={i.check_id} description={rule(i.check_id)} /> },
                { key: "c", label: t("Current value"), render: (i) => i.current_value ?? "" },
                { key: "p", label: t("Proposed value"), render: (i) => <ItemValue key={`${i.id}:${i.proposed_value ?? ""}`} batch={b.id} id={i.id} value={i.proposed_value} editable={editable} /> },
              ]} />
          )
        ) : diff.isLoading ? <Skeleton lines={4} label={t("Loading the changes")} /> : diff.isError ? <ErrorState heading={t("The changes could not be loaded")} retryLabel={t("Try again")} onRetry={() => void diff.refetch()} /> : !changes.length ? <EmptyState heading={t("No value changes yet")} body={t("Items without a proposed value change nothing.")} /> : (
          <DataTable id="batch-diff" label={t("Before and after")} rows={changes} rowKey={(c) => c.key}
            columns={[
              { key: "k", label: t("Record"), render: (c) => <span className="mx-code">{displayKey(c.record)}</span>, sort: (c) => c.record },
              { key: "f", label: t("Field"), render: (c) => <FieldChip code={`${c.table}.${c.field}`} description={describeField(`${c.table}.${c.field}`) ?? undefined} /> },
              { key: "b", label: t("Before"), render: (c) => c.before ?? "" },
              { key: "a", label: t("After"), render: (c) => <strong>{c.after}</strong> },
              { key: "r", label: t("Rule"), render: (c) => <FieldChip code={c.rule} description={rule(c.rule)} /> },
            ]} />
        )}
      </div>
    </Card>
  );
}

export function BatchDetail({ b }: { b: BatchRow }) {
  const run = useDo();
  const people = useAssignable(true);
  const [note, setNote] = useState("");
  const [who, setWho] = useState("");
  const [ask, setAsk] = useState<"approve" | "back" | null>(null);
  // A policy gate on the fields in the batch refuses the approve with the failing rules; the batch stays a draft.
  const [blocked, setBlocked] = useState<PolicyBlock[]>([]);
  const approve = async () => {
    try { const r = await postApproveBatch(b.id, false); setBlocked([]); return r; } catch (e) { setBlocked(policyBlocks(e)); throw e; }
  };
  const can = useCan();
  const block = approveBlock(b, { approve: true }, null);
  return (
    <>
      <Card title={`${b.label} ${b.name}`} sub={BATCH_STATUS_LABEL[b.status]}>
        <p className="mx-muted">{t("{n} records, built by {who}", { n: whole(b.records), who: b.owner ?? "" })}</p>
        <div className="mx-chips">{b.modules.map((m) => <ObjChip key={m} code={m} />)}</div>
        {b.returned ? <p>{t("Sent back by {who}: {note}", { who: b.returned.by ?? "", note: b.returned.note ?? "" })}</p> : null}
        {b.status === "exported" ? <p>{sentLine(b, day)}</p> : null}
        {b.verification ? <p>{t("After the load: {a} fixed, {b} still failing", { a: whole(b.verification.fixed), b: whole(b.verification.stillFailing) })}</p> : null}
        {block ? <p className="mx-muted">{block}</p> : null}
        {b.status === "draft" ? <ApproveImpact batchId={b.id} modules={b.modules} records={b.records} /> : null}
        {b.status === "draft" ? <OpenDocuments source={{ kind: "assessment", subjectKind: "fix_batch", subjectId: b.id }} /> : null}
        <div className="mx-row">
          <Button variant="primary" title={!can("approve") ? t("Your role cannot approve a batch.") : b.status !== "draft" ? t("Only a draft batch can be approved or sent back.") : t("Approve the batch for loading.")} disabled={b.status !== "draft" || !can("approve")} onClick={() => setAsk("approve")}>{t("Approve")}</Button>
          <Button variant="secondary" title={!can("approve") ? t("Your role cannot approve a batch.") : b.status !== "draft" ? t("Only a draft batch can be approved or sent back.") : t("Send the batch back to its owner.")} disabled={b.status !== "draft" || !can("approve")} onClick={() => setAsk("back")}>{t("Send back")}</Button>
        </div>
        <Field label={t("Hand over to")}>
          <Select value={who} onChange={(e) => setWho(e.target.value)} options={[{ value: "", label: t("Pick a person") }, ...(people.data ?? []).map((p) => ({ value: p.id, label: p.name }))]} />
        </Field>
        <Button variant="ghost" title={!can("assign") ? t("Your role cannot hand over a batch.") : !who ? t("Pick a person first.") : t("Hand the batch to this person.")} disabled={!who || !can("assign")} onClick={() => void run(() => reassignBatch(b.id, who), () => t("The batch is handed over."))}>{t("Hand over")}</Button>
        {can("export") ? (
          <Button variant="secondary" onClick={() => void run(async () => downloadBatchSheet(b.name, (await getBatch(b.id)).items), (name) => t("Saved {name}.", { name }))}>{t("Download the batch sheet")}</Button>
        ) : null}
      </Card>
      {blocked.length ? <PolicyBlocked blocks={blocked} sub={t("Fix the failing rules, then approve again.")} /> : null}
      <BatchContent b={b} />
      <Card title={t("Trail")}><Trail id={b.id} /></Card>
      <BatchHistory batchId={b.id} />
      <Confirm open={ask === "approve"} title={t("Approve this batch?")} confirmLabel={t("Approve")} cancelLabel={t("Cancel")} onCancel={() => setAsk(null)}
        onConfirm={() => { setAsk(null); void run(approve, () => t("The batch is approved.")); }}>
        {t("{n} records go to the approved list.", { n: whole(b.records) })}
      </Confirm>
      <Confirm open={ask === "back"} title={t("Send this batch back?")} confirmLabel={t("Send back")} cancelLabel={t("Cancel")} danger onCancel={() => setAsk(null)}
        onConfirm={() => { if (!note.trim()) return; setAsk(null); void run(() => postSendBack(b.id, note.trim()), () => t("The batch is sent back.")); setNote(""); }}>
        <Field label={t("Reason")}><Input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        {note.trim() ? null : <p className="mx-muted" role="status">{t("A reason is required.")}</p>}
      </Confirm>
    </>
  );
}

function Batches() {
  const stacked = useStacked();
  const q = useBatches();
  // ?batch= picks a batch on arrival, by id or by its B- label, so links from People and Home land on it.
  const [pick, setPick] = useState<string | null>(useSearchParams().get("batch"));
  const sel = q.rows.find((r) => r.id === pick || r.label === pick) ?? null;
  const detail = sel ? <BatchDetail b={sel} /> : <EmptyState heading={t("Pick a batch")} body={t("Its records and trail show here.")} />;
  return (
    <div className="mx-split">
      <div className="mx-col">
        <Card title={t("Remediation batches")} sub={t("{n} batches", { n: q.rows.length })}>
          {q.isLoading ? <Skeleton lines={5} label={t("Loading batches")} /> : q.isError ? <ErrorState heading={t("Batches could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /> : !q.rows.length ? <EmptyState heading={t("No batches yet")} body={t("Approve fixes in the work queue to create a batch.")} /> : (
            <DataTable id="approval-batches" viewMenu label={t("Batches")} rows={q.rows} rowKey={(r: BatchRow) => r.id} selected={sel?.id ?? null} onSelect={(r) => setPick(r.id)}
              columns={[
                { key: "b", label: t("Batch"), render: (r) => <span title={r.name}><span className="mx-code">{r.label}</span> {r.name}</span>, sort: (r) => r.label },
                { key: "s", label: t("Status"), render: (r) => BATCH_STATUS_LABEL[r.status], sort: (r) => r.status },
                { key: "o", label: t("Objects"), render: (r) => <span className="mx-chips">{r.modules.map((m) => <ObjChip key={m} code={m} />)}</span> },
                { key: "n", label: t("Records"), render: (r) => whole(r.records), sort: (r) => r.records, align: "end" },
                { key: "u", label: t("Built by"), render: (r) => r.owner ?? "", sort: (r) => r.owner ?? "" },
                { key: "d", label: t("Due"), render: (r) => day(r.dueAt), sort: (r) => r.dueAt ?? "" },
              ]} />
          )}
        </Card>
        <MergeRequests />
      </div>
      {stacked ? <Sheet open={!!sel} onClose={() => setPick(null)} label={t("Batch")} closeLabel={t("Close")}>{detail}</Sheet> : <div className="mx-col">{detail}</div>}
    </div>
  );
}

function RunPanel({ id }: { id: string }) {
  const fx = useFixture();
  const run = useDo();
  const ok = useCan()("approve");
  const q = useQuery({ queryKey: ["v2", "batch-run", fx, id], queryFn: () => getBatchRun(id), retry: false });
  const r: WritebackRun | undefined = q.data;
  if (q.isLoading) return <Skeleton lines={2} label={t("Loading the run")} />;
  if (!r) return <EmptyState heading={t("No send has run for this batch.")} />;
  const open = OPEN_RUN.includes(r.status);
  return (
    <>
      <dl className="mx-tiles">
        <StatTile label={t("Sent")} value={whole(r.counts.committed)} note={t("Changes written to SAP")} />
        <StatTile label={t("Failed")} value={whole(r.counts.failed)} note={t("Changes SAP refused")} />
        <StatTile label={t("Waiting")} value={whole(r.counts.pending)} note={t("Changes not sent yet")} />
        <StatTile label={t("Needs a check")} value={whole(r.counts.needs_check)} note={t("Changes to confirm in SAP")} />
      </dl>
      {r.pause_reason ? <p>{r.pause_reason}</p> : null}
      {r.errors.map((e) => <p key={e} className="mx-muted">{e}</p>)}
      <ProductionRefusal text={[r.pause_reason, ...r.errors].find((x) => !!x && productionRefusal(x))} />
      <div className="mx-row">
        <Button variant="secondary" title={!ok ? t("Your role cannot change a run.") : !open ? t("The run has finished.") : t("Resume the paused run.")} disabled={!open || !ok} onClick={() => void run(() => resumeBatchRun(id), () => t("The run resumes."))}>{t("Resume")}</Button>
        <Button variant="secondary" title={!ok ? t("Your role cannot change a run.") : !open ? t("The run has finished.") : t("Stop the run.")} disabled={!open || !ok} onClick={() => void run(() => cancelBatchRun(id), () => t("The run is cancelled."))}>{t("Cancel run")}</Button>
        <Button variant="secondary" title={!ok ? t("Your role cannot change a run.") : open ? t("Wait for the run to finish.") : r.counts.failed === 0 ? t("No records failed.") : t("Send the failed records again.")} disabled={open || r.counts.failed === 0 || !ok} onClick={() => void run(() => retryFailedBatchRun(id), () => t("Failed records go again."))}>{t("Retry failed")}</Button>
      </div>
      <RunRecords id={id} />
    </>
  );
}

function SendDetail({ b, live }: { b: BatchRow; live: boolean }) {
  const run = useDo();
  const ok = useCan()("approve");
  const [chk, setChk] = useState<BatchWritebackCheck | null>(null);
  // A 409 from the send is a refusal with its own sentence (open documents found after approval); anything else is a toast.
  const [refused, setRefused] = useState<unknown>(null);
  const send = async () => {
    setRefused(null);
    try { await sendBatchWriteback(b.id); } catch (e) {
      if (isRefusal(e)) setRefused(e); else await run(() => Promise.reject(e), () => "");
      return;
    }
    await run(async () => undefined, () => t("The send has started."));
  };
  return (
    <Card title={`${b.label} ${b.name}`} sub={t("{n} records", { n: whole(b.records) })}>
      {!live ? <p className="mx-muted">{t("Live write-back is off. The batch goes out as an export for the SAP load.")}</p> : null}
      <div className="mx-row">
        <Button variant="secondary" onClick={() => void run(() => checkBatchWriteback(b.id), (x) => t("Check done, {n} records can be sent.", { n: whole(x.bapi) })).then((x) => setChk(x))}>{t("Check with SAP")}</Button>
        <Button variant="primary" title={!ok ? t("Your role cannot send a batch.") : !live ? t("Live write-back is off.") : b.status !== "approved" ? t("Approve the batch first.") : t("Write the batch to SAP.")} disabled={!live || b.status !== "approved" || !ok} onClick={() => void send()}>{t("Send to SAP")}</Button>
      </div>
      {refused ? <SendRefusal error={refused} batchId={b.id} fallback={t("The send was refused.")} /> : null}
      {chk ? (
        <DataTable label={t("Fields in this batch")} rows={chk.fields} rowKey={(f) => `${f.record_key}-${f.field}`} height={240}
          columns={[
            { key: "r", label: t("Record"), render: (f) => displayKey(f.record_key) },
            { key: "f", label: t("Field"), render: (f) => <FieldChip code={f.field} description={f.reason ?? undefined} /> },
            { key: "d", label: t("Goes by"), render: (f) => f.delivery },
          ]} />
      ) : null}
      {chk?.errors.map((e) => <p key={e} className="mx-muted">{e}</p>)}
      <ExportPanel b={b} />
      <RunPanel id={b.id} />
    </Card>
  );
}

function Send() {
  const fx = useFixture();
  const run = useDo();
  const stacked = useStacked();
  const wb = useQuery({ queryKey: ["v2", "writeback-approvals", fx], queryFn: getPendingWritebacks, retry: false });
  const bq = useBatches();
  const [pick, setPick] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const ok = useCan()("approve");
  const live = wb.data?.live_enabled ?? false;
  const ready = bq.rows.filter((b) => b.status === "approved" || b.status === "awaiting_load" || b.status === "exported");
  const sel = ready.find((r) => r.id === pick) ?? null;
  const detail = sel ? <SendDetail b={sel} live={live} /> : <EmptyState heading={t("Pick a batch")} body={t("Check it with SAP, then send it.")} />;
  const pending = wb.data?.approvals ?? [];
  return (
    <div className="mx-split">
      <div className="mx-col">
        <Card title={t("Waiting for a second person")} sub={t("{n} write-backs", { n: pending.length })}>
          {wb.isLoading ? <Skeleton lines={3} label={t("Loading approvals")} /> : wb.isError ? <ErrorState heading={t("Approvals could not be loaded")} retryLabel={t("Try again")} onRetry={() => void wb.refetch()} /> : !pending.length ? <EmptyState heading={t("Nothing waits for approval")} body={t("Batches appear here when a cleaner sends fixes for approval.")} /> : (
            <DataTable id="approval-writebacks" viewMenu label={t("Write-back approvals")} rows={pending} rowKey={(p: PendingWriteback) => p.id}
              columns={[
                { key: "m", label: t("Object"), render: (p) => (p.module ? <ObjChip code={p.module} /> : "") },
                { key: "c", label: t("Rule"), render: (p) => (p.check_id ? <FieldChip code={p.check_id} description={p.rule_message ?? undefined} /> : "") },
                { key: "n", label: t("Records"), render: (p) => whole(p.records_updated), align: "end" },
                { key: "u", label: t("Asked by"), value: (p) => p.requested_by_name ?? "", render: (p) => (
                  <span className="mx-row-end"><span>{p.requested_by_name ?? ""}</span>
                    <span className="mx-row-acts"><Button variant="secondary" title={!ok ? t("Your role cannot approve a write-back.") : busy === p.id ? t("Working on it, wait for it to finish.") : t("Approve this write-back.")} disabled={busy === p.id || !ok} onClick={(e) => { e.stopPropagation(); setBusy(p.id); void run(() => approveWriteback(p.id), writebackOutcome).finally(() => setBusy(null)); }}>{t("Approve")}</Button></span>
                  </span>) },
              ]} />
          )}
        </Card>
        <Card title={t("Approved batches")} sub={t("{n} batches", { n: ready.length })}>
          {!ready.length ? <EmptyState heading={t("No approved batches")} body={t("Approve a batch to see it here.")} /> : (
            <DataTable id="approved-batches" viewMenu label={t("Approved batches")} rows={ready} rowKey={(r: BatchRow) => r.id} selected={sel?.id ?? null} onSelect={(r) => setPick(r.id)}
              columns={[
                { key: "b", label: t("Batch"), render: (r) => `${r.label} ${r.name}`, sort: (r) => r.label },
                { key: "s", label: t("Status"), render: (r) => BATCH_STATUS_LABEL[r.status], sort: (r) => r.status },
                { key: "n", label: t("Records"), render: (r) => whole(r.records), sort: (r) => r.records, align: "end" },
              ]} />
          )}
        </Card>
      </div>
      {stacked ? <Sheet open={!!sel} onClose={() => setPick(null)} label={t("Send to SAP")} closeLabel={t("Close")}>{detail}</Sheet> : <div className="mx-col">{detail}</div>}
    </div>
  );
}

/** Approvals: remediation batches to approve or send back, and the write-back to SAP. */
export function Approvals() {
  useInterfaceLang();
  const bq = useBatches();
  const [tab, setTab] = useState("batches");
  useAletheiaScope({
    key: "approvals", label: t("Asking about approvals"), suggestions: [t("Which batches wait for approval?")],
    answer: () => {
      const w = bq.rows.filter((b) => b.status === "draft");
      return { text: t("{n} batches wait for approval.", { n: w.length }), evidence: w.slice(0, 3).map((b) => `${b.label} ${b.name}`), actions: [] };
    },
  });
  const crumbs = useCrumbs();
  if (!useCan()("approve")) return <EmptyState heading={t("You do not have access to {section}", { section: t("Approvals") })} body={t("Ask a tenant administrator for access.")} />;
  return (
    <>
      <PageHeader crumbs={crumbs("work", t("Approvals"))} stepper={<Flow label={t("Approval")} at={1} steps={[t("Proposed"), t("Reviewed"), t("Approved"), t("Sent to SAP")]} />} title={t("Approvals")} context={t("Four eyes before anything reaches SAP")} />
      <Tabs idBase="mx-apr" label={t("Approval views")} value={tab} onChange={setTab}
        items={[{ id: "batches", label: t("Batches") }, { id: "send", label: t("Send to SAP") }]} />
      <div id={`mx-apr-panel-${tab}`} role="tabpanel" aria-labelledby={`mx-apr-tab-${tab}`}>{tab === "batches" ? <Batches /> : <Send />}</div>
    </>
  );
}
