"use client";

/**
 * Field usage: for each extracted field, which steps write it, which read it, how often, when last, how full it is and whether it
 * can be left out. A proposal to leave a field out needs a note from its owner and changes nothing else: no rule is switched off.
 */
import Link from "next/link";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { decideExclusions, getFieldUsage, type ExclusionReason, type FieldUsage as Usage, type UsageState } from "@/lib/api/v2/field-usage";
import { errorSentence } from "@/lib/api/v2/client";
import { useFixture } from "@/lib/api/v2/fixture";
import { formatDate } from "@/lib/format";
import { roleReason, useCan } from "@/lib/permissions";
import { whole } from "@/lib/v2/format";
import { useV2Href } from "@/lib/v2/hooks";
import { t } from "@/lib/v2/i18n";
import { describeField } from "@/lib/v2/sap-fields";
import { Badge, Button, Chip, Confirm, DataTable, EmptyState, ErrorState, Field, FieldChip, Input, Skeleton, useToast } from "@/ui/kit";
import { EvidenceLine } from "./EvidenceLine";
import { FieldActions } from "./FieldActions";

const STATE: Record<UsageState, () => string> = {
  used: () => t("Used"), written_not_read: () => t("Written, not read"), filled_never_changed: () => t("Filled, never changed"), unused: () => t("Unused"), unknown: () => t("Not known"),
};
const REASON: Record<ExclusionReason, () => string> = {
  never_filled: () => t("No row holds a value in this field."),
  never_changed_one_value: () => t("The field holds one value and no step changes it."),
  not_in_any_step: () => t("No step writes or reads it, and under 1% of rows are filled."),
};
const STATES: UsageState[] = ["used", "written_not_read", "filled_never_changed", "unused", "unknown"];
const PENDING = "pending";

export function FieldUsage({ systemId, module }: { systemId: string; module?: string }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan();
  const href = useV2Href();
  const [state, setState] = useState<UsageState | "">("");
  const [proposed, setProposed] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [ask, setAsk] = useState<{ row: Usage; decision: "approve" | "reject" } | null>(null);
  const [note, setNote] = useState("");
  const q = useQuery({ queryKey: ["v2", "field-usage", fx, systemId, module ?? "", state], queryFn: () => getFieldUsage(systemId, { module: module ?? "", state: state || undefined, limit: 500 }), enabled: !!systemId && !!module, retry: false });
  const decide = useMutation({
    mutationFn: (v: { id: string; decision: "approve" | "reject"; note: string }) => decideExclusions({ ids: [v.id], decision: v.decision, note: v.note }),
    onSuccess: (r) => { setAsk(null); setNote(""); toast(r.skipped.length ? r.skipped[0].reason : t("Your decision is saved."), r.skipped.length ? "info" : "good"); void qc.invalidateQueries({ queryKey: ["v2"] }); },
    onError: (e) => { setAsk(null); toast(errorSentence(e, t("The decision was not saved. Try again.")), "bad"); },
  });
  const none = <EmptyState heading={t("No field usage yet")} body={t("Field usage needs the field and document evidence of this system.")} action={<Link className="mx-btn" data-variant="secondary" href={href("/mdm/processes")}>{t("Read the evidence")}</Link>} />;
  if (!systemId) return none;
  if (q.isPending) return <Skeleton lines={6} label={t("Loading field usage")} />;
  if (q.isError) return <ErrorState heading={t("Field usage could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const { evidence, items, counts } = q.data;
  if (!evidence) return none;
  const shown = proposed ? items.filter((u) => u.exclusion?.status === PENDING) : items;
  const nProposed = items.filter((u) => u.exclusion?.status === PENDING).length;
  const key = (u: Usage) => `${u.table}.${u.field}`;
  const sel = shown.find((u) => key(u) === open) ?? null;
  const why = !can("approve") ? roleReason("approve") : undefined;
  const go = () => { if (ask && note.trim()) decide.mutate({ id: ask.row.exclusion!.id, decision: ask.decision, note: note.trim() }); };
  return (
    <div className="mx-col">
      <span className="mx-chips" role="group" aria-label={t("Filter by state")}>
        <Chip selected={state === "" && !proposed} onClick={() => { setState(""); setProposed(false); }}>{t("All")}</Chip>
        {STATES.map((s) => <Chip key={s} selected={state === s} count={counts[s] ?? 0} onClick={() => { setState(state === s ? "" : s); setProposed(false); }}>{STATE[s]()}</Chip>)}
        <Chip selected={proposed} count={nProposed} onClick={() => setProposed(!proposed)}>{t("Proposed for exclusion")}</Chip>
      </span>
      {!shown.length ? <EmptyState heading={t("No field in this view")} body={t("Pick another state to see the rest.")} /> : (
        <DataTable<Usage> label={t("Field usage")} rows={shown} rowKey={key} height={420} onSelect={(u) => setOpen(open === key(u) ? null : key(u))}
          expand={{ id: sel ? key(sel) : null, height: 380, render: (u) => (
            <div className="mx-col">
              {u.exclusion?.status === PENDING ? (
                <section className="mx-section" aria-label={t("Proposed for exclusion")}>
                  <p><strong>{t("Proposed for exclusion")}</strong> {REASON[u.exclusion.reason]()}</p>
                  <p className="mx-muted">{Object.entries(u.exclusion.evidence).map(([k, v]) => `${k.replace(/_/g, " ")}: ${v ?? t("n/a")}`).join(", ")}</p>
                  <div className="mx-row">
                    <Button variant="primary" disabled={!can("approve")} title={why ?? t("Record that this field can be left out. Nothing else changes.")} onClick={() => setAsk({ row: u, decision: "approve" })}>{t("Approve exclusion")}</Button>
                    <Button variant="secondary" disabled={!can("approve")} title={why ?? t("Keep the field in use")} onClick={() => setAsk({ row: u, decision: "reject" })}>{t("Keep the field")}</Button>
                  </div>
                </section>
              ) : null}
              <FieldActions systemId={systemId} query={{ table: u.table, field: u.field }} />
            </div>
          ) }}
          columns={[
            { key: "f", label: t("Field"), sort: key, render: (u) => <FieldChip code={key(u)} description={describeField(key(u)) ?? undefined} /> },
            { key: "s", label: t("State"), sort: (u) => u.state, render: (u) => <span>{STATE[u.state]()} {u.excluded ? <Badge tone="neutral">{t("Excluded")}</Badge> : u.exclusion?.status === PENDING ? <Badge tone="watch">{t("Proposed")}</Badge> : null}</span> },
            { key: "w", label: t("Written by (steps)"), align: "end", sort: (u) => u.write_steps, render: (u) => whole(u.write_steps) },
            { key: "r", label: t("Read by (steps)"), align: "end", sort: (u) => u.read_steps, render: (u) => whole(u.read_steps) },
            { key: "e", label: t("Times written"), align: "end", sort: (u) => u.write_events, render: (u) => whole(u.write_events) },
            { key: "l", label: t("Last written"), sort: (u) => u.last_write_at ?? "", render: (u) => (u.last_write_at ? formatDate(u.last_write_at, "date") : t("Not in the window")) },
            { key: "p", label: t("Filled"), align: "end", sort: (u) => u.fill_rate ?? -1, render: (u) => (u.fill_rate == null ? t("Not known") : `${Math.round(u.fill_rate * 100)}%`) },
            { key: "u", label: t("Rules"), align: "end", sort: (u) => u.rule_count, render: (u) => whole(u.rule_count) },
          ]} />
      )}
      <EvidenceLine evidence={evidence} />
      <Confirm open={ask !== null} title={ask?.decision === "approve" ? t("Leave this field out?") : t("Keep this field?")} confirmLabel={ask?.decision === "approve" ? t("Approve exclusion") : t("Keep the field")} cancelLabel={t("Cancel")} onCancel={() => { setAsk(null); setNote(""); }} onConfirm={go}>
        <p>{ask ? key(ask.row) : ""}{" "}{t("An approved exclusion is recorded and shown here. It does not switch a rule off or change a load.")}</p>
        <Field label={t("Note")}><Input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        {!note.trim() ? <p className="mx-muted" role="status">{t("A note is required.")}</p> : null}
      </Confirm>
    </div>
  );
}
