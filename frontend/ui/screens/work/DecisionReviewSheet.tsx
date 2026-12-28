"use client";

import { useState } from "react";
import { getLedgerTrail, type Review } from "@/lib/api/v2/ledger";
import { roleReason, useCan } from "@/lib/permissions";
import { t } from "@/lib/v2/i18n";
import { Badge, Button, DataTable, ErrorState, Field, FieldChip, Input, Skeleton, useSheet } from "@/ui/kit";
import { useQ } from "../people/common";
import { useResolveReviews } from "./DecisionReviews";
import { changeText, decisionWords, judgedFieldText } from "./decisionText";
import { fieldText } from "./shared";

/** One review: the values before and after, the decision's note, and the three ways to settle it. */
export function DecisionReviewSheet({ review: r }: { review: Review }) {
  const can = useCan();
  const sheet = useSheet();
  const { resolve, pending } = useResolveReviews();
  const [note, setNote] = useState("");
  const [needNote, setNeedNote] = useState(false);
  const trail = useQ(["ledger-trail", r.module, r.record_key], () => getLedgerTrail(r.module, r.record_key));
  const made = (trail.data?.items ?? []).filter((x) => x.check_id === r.check_id && x.decision !== "reopen").at(-1);
  const permit = can("approve");
  const live = r.status === "open" || r.status === "shadow";
  const fields = [...new Set([...r.changed_fields, ...Object.keys(r.before_values ?? {}), ...Object.keys(r.after_values ?? {})])];
  const hasValues = !!(r.before_values || r.after_values);
  const rows = !hasValues ? [] : fields.map((f) => ({ field: f, before: r.before_values?.[f] ?? null, after: r.after_values?.[f] ?? null, changed: r.changed_fields.includes(f) }));
  const act = async (action: "confirm" | "revise" | "dismiss") => {
    if (action === "confirm" && !note.trim()) { setNeedNote(true); return; }
    const res = await resolve([r.id], action, note.trim());
    if (!res) return;
    if (action === "revise") sheet.open("record", { module: r.module, recordKey: r.record_key, version: r.version_id ?? undefined });
    else sheet.close();
  };
  return (
    <div className="mx-col">
      <h2 className="mx-card-t">{t("Decision to review")}</h2>
      <p><code className="mx-code">{r.record_key}</code> <FieldChip code={r.check_id} description={r.rule_message ?? ""} /></p>
      <p>{decisionWords(r)}{r.decided_by ? `, ${r.decided_by}` : ""}</p>
      <p>{changeText(r)}</p>
      {r.kind === "source_edit" && r.changed_fields.length ? <p>{t("Fields changed: {list}", { list: r.changed_fields.join(", ") })}</p> : null}
      {r.kind === "source_edit" && judgedFieldText(r) ? <p role="status">{judgedFieldText(r)}</p> : null}
      {r.timing === "before_decision" ? <p className="mx-muted" role="status">{t("This record had already changed in SAP when the decision was made.")}</p> : null}
      {rows.length ? (
        <DataTable label={t("Values before and after")} rows={rows} rowKey={(x) => x.field} height={240}
          columns={[
            { key: "f", label: t("Field"), render: (x) => <FieldChip code={x.field} description={fieldText(x.field)} /> },
            { key: "b", label: t("Before"), render: (x) => x.before ?? t("Blank") },
            { key: "a", label: t("After"), render: (x) => x.after ?? t("Blank") },
            { key: "c", label: "", render: (x) => (x.changed ? <Badge tone="watch">{t("Changed")}</Badge> : null) },
          ]} />
      ) : <p className="mx-muted">{r.changed_fields.length ? <>{r.changed_fields.map((f) => <FieldChip key={f} code={f} description={fieldText(f)} />)}{" "}</> : null}{r.kind === "source_edit" ? t("The values of an edit in SAP are not kept. Open the record to see what it holds now.") : t("No values were kept for this decision.")}</p>}
      {trail.isPending ? <Skeleton lines={2} label={t("Loading the decision note")} />
        : trail.isError ? <ErrorState heading={t("The decision note could not be loaded")} retryLabel={t("Try again")} onRetry={() => void trail.refetch()} />
        : <p><span className="mx-cap">{t("Note")}</span> {made?.note ?? t("No note was left with this decision.")}</p>}
      {live ? (
        <>
          <Field label={t("Reason")} hint={t("Needed to keep the decision.")}><Input value={note} onChange={(e) => { setNote(e.target.value); setNeedNote(false); }} /></Field>
          {needNote ? <p role="alert" className="mx-muted">{t("Give a reason to keep the decision.")}</p> : null}
          <div className="mx-links">
            <Button variant="primary" disabled={!permit || pending} title={permit ? t("The decision stands. Your reason is kept with it.") : roleReason("approve")} onClick={() => void act("confirm")}>{t("Keep the decision")}</Button>
            <Button variant="secondary" disabled={!permit || pending} title={permit ? t("Withdraw the decision and open the record") : roleReason("approve")} onClick={() => void act("revise")}>{t("Take the decision back")}</Button>
            {r.kind === "source_edit" ? <Button variant="secondary" disabled={!permit || pending} title={permit ? t("The edit in SAP does not matter for this decision") : roleReason("approve")} onClick={() => void act("dismiss")}>{t("Not relevant")}</Button> : null}
          </div>
        </>
      ) : <p className="mx-muted" role="status">{t("This review was already settled.")}</p>}
    </div>
  );
}
