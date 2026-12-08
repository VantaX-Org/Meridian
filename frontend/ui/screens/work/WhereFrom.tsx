"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { createRuleVersion } from "@/lib/api/v2/rulelib";
import type { RootCauseOrigin } from "@/lib/api/v2/object";
import { useFindingRootCause } from "@/lib/v2/object-queries";
import { formatDate } from "@/lib/format";
import { whole } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { roleReason, useCan } from "@/lib/permissions";
import { Button, Card, DataTable, EmptyState, ErrorState, Field, Sheet, Skeleton, Textarea, useToast } from "@/ui/kit";

const ORIGIN: Record<RootCauseOrigin["origin"], () => string> = {
  interface: () => t("Interface or batch"), dialog: () => t("Entered by hand"), migration: () => t("Migration"), unknown: () => t("Unknown"),
};

/** SAP YYYYMMDD as a date; anything else as it came. */
const sapDay = (d?: string) => (d && /^\d{8}$/.test(d) ? formatDate(`${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6)}`, "date") : d ?? "");
const span = (o: RootCauseOrigin) => (!o.last_date ? t("n/a") : o.first_date && o.first_date !== o.last_date ? t("{from} to {to}", { from: sapDay(o.first_date), to: sapDay(o.last_date) }) : sapDay(o.last_date));

/** Failing records summed by one part of the origin (user or transaction), largest first. */
function countBy(origins: RootCauseOrigin[], part: (o: RootCauseOrigin) => string) {
  const m = new Map<string, number>();
  for (const o of origins) m.set(part(o), (m.get(part(o)) ?? 0) + o.records);
  return [...m].map(([name, records]) => ({ name, records })).sort((a, b) => b.records - a.records || a.name.localeCompare(b.name));
}

/**
 * Where the failing values of one rule came from: who last set them, in which transaction and when, from the SAP
 * change documents (GET /versions/{v}/findings/{check_id}/root-cause). "Stop it at source" drafts a rule version
 * at severity critical, which the DQ firewall blocks at entry once a steward activates it.
 */
export function WhereFrom({ versionId, checkId }: { versionId: string | null | undefined; checkId: string }) {
  const q = useFindingRootCause(checkId, versionId);
  const [stop, setStop] = useState(false);
  const d = q.data;
  return (
    <Card title={t("Where this came from")} sub={t("Who last set the failing values, in which transaction and when, from the SAP change documents")}>
      {!versionId ? <EmptyState heading={t("No run")} body={t("This finding names no run, so its origin cannot be traced.")} />
        : q.isPending ? <Skeleton lines={3} label={t("Tracing where the values came from")} />
        : q.isError || !d ? <ErrorState heading={t("The origin could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : d.status !== "computed" || !d.origins.length ? (
          <EmptyState heading={t("No origin yet")} body={d.status === "not_applicable" ? t("This rule has no single field to trace.")
            : d.status === "unavailable" ? t("The source system keeps no change documents for this field.")
            : t("The origin is traced after the run; look again once the worker has finished.")} />
        ) : (
          <div className="mx-col">
            {d.summary ? <p>{d.summary}</p> : null}
            <DataTable<RootCauseOrigin> label={t("Origins of the failing values")} rows={d.origins} rowKey={(o) => `${o.origin}:${o.username}:${o.tcode}`} columns={[
              { key: "user", label: t("User"), render: (o) => o.username || t("n/a") },
              { key: "tcode", label: t("Transaction"), render: (o) => o.tcode || t("n/a") },
              { key: "origin", label: t("Origin"), render: (o) => ORIGIN[o.origin]() },
              { key: "when", label: t("Last set"), render: span },
              { key: "rec", label: t("Records"), align: "end", render: (o) => whole(o.records) },
              { key: "share", label: t("Share"), align: "end", render: (o) => `${whole(o.share)}%` },
            ]} />
            <div className="mx-row">
              <Counts label={t("Failing values by user")} rows={countBy(d.origins, (o) => o.username || t("n/a"))} />
              <Counts label={t("Failing values by transaction")} rows={countBy(d.origins, (o) => o.tcode || t("n/a"))} />
            </div>
            <p className="mx-muted">{t("{n} of {total} failing records traced", { n: whole(d.analysed), total: whole(d.total) })}</p>
            <div><Button variant="primary" onClick={() => setStop(true)}>{t("Stop it at source")}</Button></div>
            <StopAtSource open={stop} onClose={() => setStop(false)} checkId={checkId} top={d.origins[0]} />
          </div>
        )}
    </Card>
  );
}

function Counts({ label, rows }: { label: string; rows: { name: string; records: number }[] }) {
  return (
    <DataTable<{ name: string; records: number }> label={label} rows={rows} rowKey={(r) => r.name} columns={[
      { key: "name", label: label, render: (r) => r.name },
      { key: "rec", label: t("Records"), align: "end", render: (r) => whole(r.records) },
    ]} />
  );
}

/** Pre-filled firewall rule for the steward to review: the rule at severity critical, saved as a draft version. */
function StopAtSource({ open, onClose, checkId, top }: { open: boolean; onClose: () => void; checkId: string; top: RootCauseOrigin }) {
  const can = useCan();
  const toast = useToast();
  const qc = useQueryClient();
  const [note, setNote] = useState(() => t("Block at entry: {share}% of the failing values were last set by {user} in {tcode}.", {
    share: whole(top.share), user: top.username || t("n/a"), tcode: top.tcode || t("n/a"),
  }));
  const save = useMutation({
    mutationFn: () => createRuleVersion(checkId, { severity: "critical" }, note.trim()),
    onSuccess: () => { toast(t("Saved as a draft. Activate it in Rules and the firewall blocks these values at entry."), "good"); void qc.invalidateQueries(); onClose(); },
    onError: (e) => toast(e instanceof Error ? e.message : t("The draft could not be saved"), "bad"),
  });
  return (
    <Sheet open={open} onClose={onClose} label={t("Stop it at source")} closeLabel={t("Close")}>
      <h2 className="mx-card-t">{t("Stop it at source")}</h2>
      <div className="mx-col">
        <p>{t("The DQ firewall blocks a record at entry when a critical rule fails. This drafts {rule} at severity critical; nothing changes until it is activated.", { rule: checkId })}</p>
        <dl className="mx-evidence">
          <dt>{t("Rule")}</dt><dd>{checkId}</dd>
          <dt>{t("Change")}</dt><dd>{t("Severity to critical")}</dd>
          <dt>{t("Main source")}</dt><dd>{`${top.username || t("n/a")}, ${top.tcode || t("n/a")}`}</dd>
        </dl>
        <Field label={t("Note")}><Textarea value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        <div className="mx-head-actions">
          <Button variant="primary" title={can("manage_rules") ? undefined : roleReason("manage_rules")} disabled={save.isPending || !can("manage_rules")} onClick={() => save.mutate()}>{t("Save as a draft")}</Button>
          <Button variant="ghost" onClick={onClose}>{t("Cancel")}</Button>
        </div>
      </div>
    </Sheet>
  );
}
