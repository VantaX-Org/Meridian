"use client";

/**
 * Open documents a change touches: one row per kind with its documents and stored amounts per currency, expandable to the
 * documents themselves. It reads either the assessment of a batch, a merge or a request (blast gate, spec W3 section 7), or the
 * open documents of one record. The gate mode is shown: in `warn` it only says what would be held, in `enforce` it holds.
 */
import { useState } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import {
  getBlastDocuments, getRecordBlast, isJob, kindsOf, loadAssessment,
  type BlastGate, type BlastKind, type BlastLevel, type BlastRisk, type SubjectKind,
} from "@/lib/api/v2/blast";
import { amountsText } from "@/lib/v2/amounts";
import { whole } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { splitKey } from "@/lib/v2/work";
import { formatDate } from "@/lib/format";
import { Badge, Button, DataTable, EmptyState, ErrorState, Skeleton, useSheet } from "@/ui/kit";
import { useEvidenceSystem } from "@/lib/v2/evidence";
import { EvidenceLine } from "@/ui/screens/mdm/catalogue/EvidenceLine";
import type { EvidenceRef } from "@/lib/api/v2/process-evidence";

export type OpenDocumentsSource =
  | { kind: "assessment"; subjectKind: SubjectKind; subjectId: string }
  | { kind: "record"; systemId: string; module: string; recordKey: string };

interface View { evidence: EvidenceRef | null; level: BlastLevel; gate: BlastGate | null; secondApprover: boolean; kinds: BlastKind[]; risks: BlastRisk[]; reason: string | null; notChecked: string[]; running: boolean; systemId: string | null }

const OBJECT_OF_KEY: Record<string, string> = { LIFNR: "vendor", KUNNR: "customer", MATNR: "material" };
const docs = (n: number) => t("{n, plural, one {# open document} other {# open documents}}", { n });

/** One sentence per risk code, from the counts the assessment holds. Never a value of a record. */
export function riskSentence(r: BlastRisk): string {
  const amounts = amountsText(r.by_currency);
  const tail = amounts ? ` (${amounts})` : "";
  const d = r.documents, n = r.records;
  const s: Record<string, () => string> = {
    merge_open_documents: () => t("The record merged away still has {docs}.", { docs: docs(d) }),
    bank_change_before_payment: () => t("{docs} of {n, plural, one {# vendor} other {# vendors}} are due within the payment window and their bank details change.", { docs: docs(d), n }),
    customer_bank_change_open_items: () => t("{n, plural, one {# customer} other {# customers}} with {docs} get new bank details.", { n, docs: docs(d) }),
    block_with_open_documents: () => t("{n, plural, one {# record gets} other {# records get}} a block while {docs} remain.", { n, docs: docs(d) }),
    reconciliation_account_open_items: () => t("The reconciliation account changes on {n, plural, one {# record} other {# records}} with {docs}.", { n, docs: docs(d) }),
    base_unit_open_documents: () => t("The base unit changes on {n, plural, one {# material} other {# materials}} with {docs} or stock.", { n, docs: docs(d) }),
    payment_terms_open_items: () => t("Payment terms change on {n, plural, one {# record} other {# records}} with {docs}.", { n, docs: docs(d) }),
  };
  return (s[r.code]?.() ?? t("{docs} on {n, plural, one {# record} other {# records}}.", { docs: docs(d), n })) + tail;
}

function useView(src: OpenDocumentsSource) {
  const fx = useFixture();
  return useQuery<View>({
    queryKey: ["v2", "open-documents", fx, src],
    retry: false,
    queryFn: async () => {
      if (src.kind === "record") {
        const r = await getRecordBlast(src.systemId, src.module, src.recordKey);
        return { evidence: r.evidence, level: r.level, gate: null, secondApprover: false, kinds: r.kinds, risks: [], reason: null, notChecked: r.not_checked, running: false, systemId: src.systemId };
      }
      const a = await loadAssessment(src.subjectKind, src.subjectId);
      if (isJob(a)) return { evidence: null, level: "unknown", gate: null, secondApprover: false, kinds: [], risks: [], reason: null, notChecked: [], running: true, systemId: null };
      return { evidence: a.evidence, level: a.level, gate: a.gate, secondApprover: a.second_approver_required, kinds: kindsOf(a), risks: a.risks, reason: a.reason ?? null, notChecked: [], running: false, systemId: a.system_id ?? null };
    },
  });
}

/** The documents behind one kind of one record, 50 at a time. A purged snapshot says so instead of showing a figure. */
function DocumentList({ systemId, object, objectId, kind }: { systemId: string; object: string; objectId: string; kind: string }) {
  const fx = useFixture();
  const q = useInfiniteQuery({
    queryKey: ["v2", "blast-documents", fx, systemId, object, objectId, kind], retry: false, initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) => getBlastDocuments({ system_id: systemId, object, object_id: objectId, kind, limit: 50, after: pageParam }),
    getNextPageParam: (p) => p.next ?? undefined,
  });
  if (q.isPending) return <Skeleton lines={3} label={t("Loading the documents")} />;
  if (q.isError) {
    const gone = (q.error as { response?: { status?: number } })?.response?.status === 410;
    return gone ? <EmptyState heading={t("The documents are no longer kept")} body={t("The data read for this evidence was removed. Read it again to see them.")} />
      : <ErrorState heading={t("The documents could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  }
  const rows = q.data.pages.flatMap((p) => p.items);
  if (!rows.length) return <EmptyState heading={t("No document of this kind")} />;
  return (
    <div className="mx-col">
      <DataTable label={t("Open documents")} rows={rows} rowKey={(d) => `${d.doc_key}-${d.item ?? ""}`} height={220}
        columns={[
          { key: "k", label: t("Document"), render: (d) => <code className="mx-code">{d.doc_key}{d.item ? ` / ${d.item}` : ""}</code> },
          { key: "d", label: t("Date"), render: (d) => (d.date ? formatDate(d.date, "date") : t("n/a")) },
          { key: "a", label: t("Amount"), align: "end", render: (d) => (d.amount == null || !d.currency ? t("No amount") : amountsText({ [d.currency]: d.amount })) },
          { key: "f", label: t("Follow-on documents"), align: "end", render: (d) => whole(d.follow_on) },
        ]} />
      {q.hasNextPage ? <Button variant="secondary" disabled={q.isFetchingNextPage} onClick={() => void q.fetchNextPage()}>{t("Show more")}</Button> : null}
    </div>
  );
}

export function OpenDocuments({ source }: { source: OpenDocumentsSource }) {
  const q = useView(source);
  const [open, setOpen] = useState<string | null>(null);
  if (q.isPending) return <Skeleton lines={2} label={t("Checking open documents")} />;
  if (q.isError || !q.data) return <ErrorState heading={t("Open documents could not be checked")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const v = q.data;
  if (v.running) return <div className="mx-col"><p className="mx-muted" role="status">{t("The open documents of this large batch are being checked.")}</p><Button variant="secondary" onClick={() => void q.refetch()}>{t("Check again")}</Button></div>;
  if (v.level === "unknown") return <p role="status">{t("Open documents could not be checked: {reason}.", { reason: v.reason ?? t("no evidence was read for this system") })}</p>;
  if (v.level === "none" || !v.kinds.length) return <div className="mx-col"><EmptyState heading={t("No open document is touched.")} /><EvidenceLine evidence={v.evidence} /></div>;
  // The documents of one record: the record itself, or the first sample record of a risk. Documents are listed per record.
  const sampleKey = source.kind === "record" ? source.recordKey : v.risks.flatMap((r) => r.sample)[0];
  const part = sampleKey ? splitKey(sampleKey).find((p) => OBJECT_OF_KEY[p.field]) : undefined;
  const sys = v.systemId;
  const canList = !!part && !!sys;
  return (
    <div className="mx-col">
      <h3 className="mx-card-t">{t("Open documents these changes touch")}</h3>
      {v.gate ? <p><Badge tone={v.gate === "enforce" ? "stop" : "info"}>{v.gate === "enforce" ? t("Gate: enforce") : v.gate === "warn" ? t("Gate: warn") : t("Gate: off")}</Badge></p> : null}
      {v.secondApprover && v.gate === "enforce" ? <p role="status"><strong>{t("A second person must approve this because of open documents")}</strong></p> : null}
      {v.level === "second_approver" && v.gate === "warn" ? <p role="status">{t("This would need a second approver once the gate is on.")}</p> : null}
      {v.risks.length ? <ul className="mx-list" aria-label={t("Risks")}>{v.risks.map((r) => <li key={r.code}>{riskSentence(r)}</li>)}</ul> : null}
      <DataTable<BlastKind> label={t("Open documents by kind")} rows={v.kinds} rowKey={(k) => k.kind} height={Math.min(280, 56 + v.kinds.length * 34)}
        onSelect={canList ? (k) => setOpen(open === k.kind ? null : k.kind) : undefined}
        expand={canList ? { id: open, height: 300, render: (k) => <DocumentList systemId={sys!} object={OBJECT_OF_KEY[part!.field]} objectId={part!.value} kind={k.kind} /> } : undefined}
        columns={[
          { key: "k", label: t("Kind"), sort: (k) => k.label, render: (k) => k.label },
          { key: "n", label: t("Documents"), align: "end", sort: (k) => k.documents, render: (k) => (k.status === "ok" ? whole(k.documents) : t("Not read")) },
          { key: "a", label: t("Amounts"), render: (k) => (k.status !== "ok" ? "" : (amountsText(k.by_currency) ?? t("Count only"))) },
          { key: "o", label: t("Oldest"), render: (k) => (k.oldest_date ? formatDate(k.oldest_date, "date") : "") },
        ]} />
      {canList ? <p className="mx-muted">{source.kind === "record" ? t("Select a kind to list its documents.") : t("Select a kind to list the documents of {key}, one of these records.", { key: sampleKey })}</p> : null}
      {v.notChecked.length ? <p className="mx-muted">{t("Not checked: {kinds}.", { kinds: v.notChecked.join(", ") })}</p> : null}
      <EvidenceLine evidence={v.evidence} />
    </div>
  );
}

/** "Open documents: {n}" on a record, opening the sheet. Hidden at zero, while loading and when the check fails: the sheet carries the states. */
export function OpenDocumentsChip({ module, recordKey }: { module: string; recordKey: string }) {
  const fx = useFixture();
  const systemId = useEvidenceSystem();
  const sheet = useSheet();
  const q = useQuery({ queryKey: ["v2", "open-documents-count", fx, systemId, module, recordKey], queryFn: () => getRecordBlast(systemId, module, recordKey), enabled: !!systemId, retry: false, staleTime: 30_000 });
  const n = (q.data?.kinds ?? []).filter((k) => k.status === "ok").reduce((a, k) => a + k.documents, 0);
  if (!n) return null;
  return <Button variant="secondary" title={t("See the open documents of this record")} onClick={() => sheet.open("open-documents", { systemId, module, recordKey })}>{t("Open documents: {n}", { n: whole(n) })}</Button>;
}
