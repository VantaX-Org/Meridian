"use client";

/** Merges held for a second person because open documents sit on the record that would be merged away. */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { approveMergeRequest, getMergeRequests, rejectMergeRequest, type MergeRequest } from "@/lib/api/v2/blast";
import { errorSentence } from "@/lib/api/v2/client";
import { useFixture } from "@/lib/api/v2/fixture";
import { roleReason, useCan } from "@/lib/permissions";
import { t } from "@/lib/v2/i18n";
import { Button, Card, Confirm, DataTable, EmptyState, ErrorState, Field, Input, Skeleton, useToast } from "@/ui/kit";
import { day } from "./shared";
import { OpenDocuments } from "./OpenDocuments";

const STATUS: Record<MergeRequest["status"], () => string> = {
  pending: () => t("Waiting"), approved: () => t("Approved"), rejected: () => t("Rejected"), expired: () => t("Expired"), merged: () => t("Merged"), failed: () => t("Failed"),
};

export function MergeRequests() {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan()("approve");
  const q = useQuery({ queryKey: ["v2", "merge-requests", fx], queryFn: () => getMergeRequests("pending"), retry: false });
  const [ask, setAsk] = useState<{ row: MergeRequest; kind: "approve" | "reject" } | null>(null);
  const [note, setNote] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const done = () => { setAsk(null); setNote(""); void qc.invalidateQueries({ queryKey: ["v2"] }); };
  const fail = (e: unknown) => { setAsk(null); toast(errorSentence(e, t("The decision was not saved. Try again.")), "bad"); };
  const approve = useMutation({ mutationFn: (v: { id: string; note: string }) => approveMergeRequest(v.id, v.note), onSuccess: () => { done(); toast(t("The merge is approved."), "good"); }, onError: fail });
  const reject = useMutation({ mutationFn: (v: { id: string; note: string }) => rejectMergeRequest(v.id, v.note), onSuccess: () => { done(); toast(t("The merge is rejected."), "good"); }, onError: fail });
  const rows = q.data?.items ?? [];
  const sel = rows.find((r) => r.id === open) ?? null;
  const reason = !can ? roleReason("approve") : undefined;
  const go = () => {
    if (!ask || (ask.kind === "reject" && !note.trim())) return;
    (ask.kind === "approve" ? approve : reject).mutate({ id: ask.row.id, note: note.trim() });
  };
  return (
    <Card title={t("Merges waiting for approval")} sub={t("{n, plural, one {# merge} other {# merges}}", { n: rows.length })}>
      {q.isPending ? <Skeleton lines={3} label={t("Loading the merges")} />
        : q.isError ? <ErrorState heading={t("The merges could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : !rows.length ? <EmptyState heading={t("No merge is waiting for approval.")} />
        : (
          <div className="mx-col">
            <DataTable<MergeRequest> id="merge-requests" label={t("Merges waiting for approval")} rows={rows} rowKey={(r) => r.id} selected={sel?.id ?? null} onSelect={(r) => setOpen(r.id)}
              columns={[
                { key: "s", label: t("Kept record"), render: (r) => <code className="mx-code">{r.survivor_key}</code> },
                { key: "m", label: t("Merged away"), render: (r) => <code className="mx-code">{r.merged_key}</code> },
                { key: "u", label: t("Asked by"), render: (r) => r.requested_by_label ?? "" },
                { key: "d", label: t("Asked"), sort: (r) => r.created_at, render: (r) => day(r.created_at) },
                { key: "t", label: t("Status"), render: (r) => STATUS[r.status]() },
                { key: "a", label: "", render: (r) => (
                  <span className="mx-row-acts">
                    <Button variant="primary" disabled={!can} title={reason ?? t("Approve this merge. It runs once you confirm.")} onClick={(e) => { e.stopPropagation(); setAsk({ row: r, kind: "approve" }); }}>{t("Approve")}</Button>
                    <Button variant="secondary" disabled={!can} title={reason ?? t("Reject this merge. Both records stay.")} onClick={(e) => { e.stopPropagation(); setAsk({ row: r, kind: "reject" }); }}>{t("Reject")}</Button>
                  </span>) },
              ]} />
            {sel ? (
              <>
                <p className="mx-muted">{sel.reason}</p>
                <OpenDocuments source={{ kind: "assessment", subjectKind: "merge", subjectId: sel.id }} />
              </>
            ) : <p className="mx-muted">{t("Pick a merge to see the open documents it touches.")}</p>}
          </div>
        )}
      <Confirm open={ask !== null} title={ask?.kind === "approve" ? t("Approve this merge?") : t("Reject this merge?")} confirmLabel={ask?.kind === "approve" ? t("Approve") : t("Reject")} cancelLabel={t("Cancel")}
        danger={ask?.kind === "reject"} onCancel={() => { setAsk(null); setNote(""); }} onConfirm={go}>
        <p>{t("{a} is folded into {b}.", { a: ask?.row.merged_key ?? "", b: ask?.row.survivor_key ?? "" })}</p>
        <Field label={ask?.kind === "approve" ? t("Note (optional)") : t("Reason")}><Input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        {ask?.kind === "reject" && !note.trim() ? <p className="mx-muted" role="status">{t("A reason is required.")}</p> : null}
      </Confirm>
    </Card>
  );
}

/** What a held merge shows in place of "Merged": the sentence and, when the request can be found, its state. `match` finds it by pair instead of by id. */
export function HeldMerge({ requestId, match }: { requestId?: string | null; match?: string[] }) {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["v2", "merge-requests", fx], queryFn: () => getMergeRequests("pending"), retry: false });
  const r = (q.data?.items ?? []).find((i) => (requestId ? i.id === requestId : match?.includes(i.match_score_id)));
  if (!requestId && !r) return null;
  return (
    <div role="status" data-testid="held-merge">
      <p><strong>{t("Sent for approval: a second person must approve this merge")}</strong></p>
      <p className="mx-muted">{r ? t("Request state: {state}, asked by {who}", { state: STATUS[r.status](), who: r.requested_by_label ?? "" }) : q.isError ? t("The state of the request could not be loaded.") : t("Request state: waiting")}</p>
    </div>
  );
}
