"use client";

/**
 * Dormant records: records, extensions and configuration values nothing has touched for months and no open document holds.
 * Leaving one out writes nothing to SAP. Setting the deletion flag is a separate draft batch that goes through approval.
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { decideDormant, draftDormantBatch, getDormant, proposeDormant, type DormantCandidate, type DormantEvidence, type DormantLevel } from "@/lib/api/v2/pruning";
import type { EvidenceRef } from "@/lib/api/v2/process-evidence";
import { errorSentence } from "@/lib/api/v2/client";
import { useFixture } from "@/lib/api/v2/fixture";
import { formatDate } from "@/lib/format";
import { roleReason, useCan } from "@/lib/permissions";
import { useEvidenceSystem } from "@/lib/v2/evidence";
import { whole } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { labelText } from "@/lib/v2/labels";
import { Button, Card, Confirm, DataTable, EmptyState, ErrorState, Field, Input, Skeleton, useSheet, useToast } from "@/ui/kit";
import { EvidenceLine } from "@/ui/screens/mdm/catalogue/EvidenceLine";

const LEVEL: Record<DormantLevel, () => string> = { record: () => t("Record"), extension: () => t("Extension"), config_value: () => t("Configuration value") };
const STATE: Record<DormantCandidate["status"], () => string> = { candidate: () => t("Candidate"), proposed: () => t("Proposed"), approved: () => t("Left out"), rejected: () => t("Kept"), superseded: () => t("Replaced") };

/** The evidence line reads `date` and `from`; the dormant list names them evidence_date and doc_from. */
const ref = (e: DormantEvidence | null): EvidenceRef | null => (e ? { run_id: e.run_id, date: e.evidence_date, from: e.doc_from } : null);

function useDormant(systemId: string, eligible?: boolean) {
  const fx = useFixture();
  return useQuery({ queryKey: ["v2", "dormant", fx, systemId, eligible ?? "all"], queryFn: () => getDormant(systemId, { eligible, limit: 500 }), enabled: !!systemId, retry: false });
}

/** The card on the cleaning plan: counts by object and the way into the sheet. */
export function DormantCard() {
  const systemId = useEvidenceSystem();
  const sheet = useSheet();
  const q = useDormant(systemId);
  const c = q.data?.counts;
  const by = Object.entries(c?.by_object ?? {});
  return (
    <Card title={t("Dormant records")} sub={t("Records nothing has touched for a long time and no document holds open.")}
      action={<Button variant="secondary" disabled={!systemId || !q.data?.items.length} title={q.data?.items.length ? undefined : t("No dormant record to open.")} onClick={() => sheet.open("dormant-records", { systemId })}>{t("Open the list")}</Button>}>
      {!systemId || q.isPending ? <Skeleton lines={3} label={t("Loading dormant records")} />
        : q.isError ? <ErrorState heading={t("Dormant records could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : !q.data.items.length ? <EmptyState heading={t("No dormant record found")} body={t("A record shows here when nothing has happened on it for {n} months and no document is open.", { n: c?.months ?? 24 })} />
        : (
          <div className="mx-col">
            <ul className="mx-list" aria-label={t("Dormant records by object")}>
              {by.map(([o, n]) => <li key={o}>{labelText(o)}: {t("{n} can be left out, {m} are blocked by open documents", { n: whole(n.eligible), m: whole(n.blocked) })}</li>)}
            </ul>
            <EvidenceLine evidence={ref(q.data.evidence)} />
          </div>
        )}
    </Card>
  );
}

type Ask = { kind: "approve" | "reject"; ids: string[] } | null;

export function DormantSheet({ arg }: { arg: { systemId: string } }) {
  const q = useDormant(arg.systemId);
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan();
  const [picked, setPicked] = useState<string[]>([]);
  const [ask, setAsk] = useState<Ask>(null);
  const [note, setNote] = useState("");
  const done = (msg: string) => { setPicked([]); setAsk(null); setNote(""); toast(msg, "good"); void qc.invalidateQueries({ queryKey: ["v2"] }); };
  const fail = (e: unknown) => { setAsk(null); toast(errorSentence(e, t("That did not work. Try again.")), "bad"); };
  const propose = useMutation({ mutationFn: (ids: string[]) => proposeDormant(ids), onSuccess: (r) => done(t("{n, plural, one {# record proposed} other {# records proposed}}", { n: r.proposed })), onError: fail });
  const decide = useMutation({ mutationFn: (v: { ids: string[]; decision: "approve" | "reject"; note: string }) => decideDormant(v.ids, v.decision, v.note), onSuccess: (r) => done(r.skipped.length ? t("{n} updated, {m} skipped", { n: r.updated, m: r.skipped.length }) : t("{n, plural, one {# record decided} other {# records decided}}", { n: r.updated })), onError: fail });
  const draft = useMutation({ mutationFn: (ids: string[]) => draftDormantBatch(ids), onSuccess: (r) => done(t("Draft batch {id} holds {n} fixes.", { id: r.batch_id, n: r.items.length })), onError: fail });
  const rows = q.data?.items ?? [];
  const sel = rows.filter((r) => picked.includes(r.id));
  const busy = propose.isPending || decide.isPending || draft.isPending;
  const may = can("analyse"), owner = can("approve");
  const go = () => {
    if (!ask || !note.trim()) return;
    decide.mutate({ ids: ask.ids, decision: ask.kind, note: note.trim() });
  };
  if (q.isPending) return <Skeleton lines={5} label={t("Loading dormant records")} />;
  if (q.isError) return <ErrorState heading={t("Dormant records could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  if (!rows.length) return <EmptyState heading={t("No dormant record found")} body={t("A record shows here when nothing has happened on it for {n} months and no document is open.", { n: q.data.counts.months ?? 24 })} />;
  const of = (status: DormantCandidate["status"]) => sel.filter((r) => r.status === status).map((r) => r.id);
  return (
    <div className="mx-col">
      <h2 className="mx-card-t">{t("Dormant records")}</h2>
      <p className="mx-muted">{t("Leaving a record out writes nothing to SAP.")}</p>
      <DataTable<DormantCandidate> label={t("Dormant records")} rows={rows} rowKey={(r) => r.id} height={360} selection="multi" selectedKeys={picked} onSelectedKeys={setPicked}
        bulkBar={(keys) => keys.length ? (
          <>
            <Button variant="primary" disabled={!may || busy || !sel.some((r) => r.status === "candidate" && r.eligible)} title={may ? t("Send the eligible candidates to their owner") : roleReason("analyse")} onClick={() => propose.mutate(sel.filter((r) => r.status === "candidate" && r.eligible).map((r) => r.id))}>{t("Propose to leave out")}</Button>
            <Button variant="secondary" disabled={!owner || busy || !of("proposed").length} title={owner ? t("Leave the proposed records out") : roleReason("approve")} onClick={() => setAsk({ kind: "approve", ids: of("proposed") })}>{t("Approve")}</Button>
            <Button variant="ghost" disabled={!owner || busy || !of("proposed").length} title={owner ? t("Keep the proposed records in use") : roleReason("approve")} onClick={() => setAsk({ kind: "reject", ids: of("proposed") })}>{t("Keep")}</Button>
            <Button variant="secondary" disabled={!may || busy || !of("approved").length} title={may ? t("Draft a batch that sets the deletion flag. It still needs approval.") : roleReason("analyse")} onClick={() => draft.mutate(of("approved"))}>{t("Draft a batch that sets the deletion flag")}</Button>
          </>
        ) : null}
        columns={[
          { key: "r", label: t("Record"), sort: (r) => r.object_id, render: (r) => <span><code className="mx-code">{r.object_id}{r.org_key ? ` ${r.org_key}` : ""}</code> {labelText(r.object)}</span> },
          { key: "l", label: t("Level"), render: (r) => LEVEL[r.level]() },
          { key: "a", label: t("Last activity"), sort: (r) => r.last_activity_at ?? "", render: (r) => (r.last_activity_at ? formatDate(r.last_activity_at, "date") : t("None found")) },
          { key: "o", label: t("Open documents"), align: "end", sort: (r) => r.open_documents, render: (r) => whole(r.open_documents) },
          { key: "n", label: t("Not checked"), render: (r) => r.not_checked.map((k) => (k === "goods_movements" ? t("Goods movements were not checked. Stock is zero and no order, requisition or production order is open.") : k)).join(" ") },
          { key: "s", label: t("Status"), render: (r) => (r.eligible ? STATE[r.status]() : t("Blocked by open documents")) },
        ]} />
      <EvidenceLine evidence={ref(q.data.evidence)} />
      <Confirm open={ask !== null} danger={ask?.kind === "reject"} title={ask?.kind === "approve" ? t("Leave these records out?") : t("Keep these records in use?")} confirmLabel={ask?.kind === "approve" ? t("Approve") : t("Keep")} cancelLabel={t("Cancel")} onCancel={() => { setAsk(null); setNote(""); }} onConfirm={go}>
        <Field label={t("Note")}><Input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        {!note.trim() ? <p className="mx-muted" role="status">{t("A note is required.")}</p> : null}
      </Confirm>
    </div>
  );
}
