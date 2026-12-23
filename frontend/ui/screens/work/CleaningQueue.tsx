"use client";

import { getTemplates } from "@/lib/api/v2/normalisation";
import { useUrlParam } from "@/lib/v2/hooks";
import { groupRule, groupTitle } from "./normGroup";
import { formatInt } from "@/lib/format";
import { useState } from "react";
import { displayKey } from "@/lib/v2/work";
import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import {
  applyProposal, approveGroup, getCleaningPropagation, approveProposal, DEFAULT_THRESHOLD, EXPORT_FORMATS, exportCleaning, getAppliedCleaning, getCleaningAudit, getCleaningGroups,
  getCleaningMetrics, getCleaningSafety, getExportOptions, getProposals, rejectGroup, rejectProposal, rollbackCleaning, sendAiFeedback, WAITING,
  type CleaningGroup, type CleaningItem, type ExportFormat,
} from "@/lib/api/v2/cleaning";
import { t } from "@/lib/v2/i18n";
import { Button, Card, Confirm, DataTable, EmptyState, ErrorState, Field, FieldChip, Input, KpiStrip, Skeleton, Tabs, Toggle, ExportMenu } from "@/ui/kit";
import { AlsoApplies } from "../clean/AlsoApplies";
import type { BatchPropagation } from "@/lib/api/v2/batches";
import { CleaningPlan } from "./CleaningPlan";
import { Dedup } from "./Dedup";
import { ObjChip } from "./ObjChip";
import { day, fieldText, useDo } from "./shared";
import { useCan } from "@/ui/screens/admin/common";
import { roleReason } from "@/lib/permissions";

const pct = (n: number | null | undefined) => (n === null || n === undefined ? t("n/a") : `${Math.round(n * 100)}%`);
/** The fields a proposal changes, as "FIELD: before → after", the same values the cleaning workbook carries. */
export function proposedChange(x: Pick<CleaningItem, "record_data_before" | "record_data_after">): string {
  const a = x.record_data_after ?? {}, b = x.record_data_before ?? {};
  const s = (v: unknown) => (v === null || v === undefined || v === "" ? t("(blank)") : String(v));
  return Object.keys(a).filter((f) => s(a[f]) !== s(b[f])).map((f) => `${f}: ${s(b[f])} → ${s(a[f])}`).join("; ");
}
/** The fields a proposal changes, with the proposed value of each, in the order the record lists them. */
export function changedFields(x: Pick<CleaningItem, "record_data_before" | "record_data_after">): [string, string][] {
  const a = x.record_data_after ?? {}, b = x.record_data_before ?? {};
  const s = (v: unknown) => (v === null || v === undefined ? "" : String(v));
  return Object.keys(a).filter((f) => s(a[f]) !== s(b[f])).map((f) => [f, s(a[f])]);
}
/** The approver's edits that differ from the proposal: what the approve call sends, empty when nothing was changed. */
export function editedValues(x: Pick<CleaningItem, "record_data_before" | "record_data_after">, typed: Record<string, string> | undefined): Record<string, string> {
  return Object.fromEntries(changedFields(x).filter(([f, v]) => typed?.[f] !== undefined && typed[f] !== v).map(([f]) => [f, typed![f]]));
}
const q = (fx: boolean, k: string, ...rest: unknown[]) => ["v2", "cleaning", fx, k, ...rest];

/** The cleaning queue: proposed fixes to approve, reject, apply and roll back, with safety, export, metrics and audit. */
export function CleaningQueue() {
  const fx = useFixture();
  const run = useDo();
  const can = useCan();
  const [tab, setTab] = useState("waiting");
  const [groupFilter] = useUrlParam<string>("group", "");
  const [g, setG] = useState<CleaningGroup | null>(null);
  const [reject, setReject] = useState<{ id?: string; domain?: string; group?: CleaningGroup } | null>(null);
  const [also, setAlso] = useState<{ name: string; p: BatchPropagation } | null>(null);
  const [teach, setTeach] = useState(true);
  const [reason, setReason] = useState("");
  const [edits, setEdits] = useState<Record<string, Record<string, string>>>({});
  const groups = useQuery({ queryKey: q(fx, "groups"), queryFn: getCleaningGroups, retry: false });
  const props = useQuery({ queryKey: q(fx, "props", tab, g?.version_id, g?.kind), queryFn: () => getProposals(tab === "approved" ? { status: "approved" } : { status: WAITING, version_id: g?.version_id, kind: g?.kind }), enabled: tab === "waiting" || tab === "approved", retry: false });
  const applied = useQuery({ queryKey: q(fx, "applied"), queryFn: getAppliedCleaning, enabled: tab === "applied", retry: false });
  const safety = useQuery({ queryKey: q(fx, "safety"), queryFn: getCleaningSafety, enabled: tab === "safety", retry: false });
  const metrics = useQuery({ queryKey: q(fx, "metrics"), queryFn: getCleaningMetrics, enabled: tab === "metrics", retry: false });
  const audit = useQuery({ queryKey: q(fx, "audit"), queryFn: getCleaningAudit, enabled: tab === "audit", retry: false });
  const opts = useQuery({ queryKey: q(fx, "opts"), queryFn: getExportOptions, enabled: tab === "export", retry: false });
  const done = () => { void groups.refetch(); void props.refetch(); void applied.refetch(); };
  const gl = (groups.data?.groups ?? []).filter((x) => !groupFilter || groupRule(x).startsWith(groupFilter));
  const templates = useQuery({ queryKey: q(fx, "norm-templates"), queryFn: () => getTemplates(), enabled: gl.some((x) => groupRule(x).startsWith("NORM_DESC:")), retry: false });
  const templateName = (id: string) => templates.data?.items.find((x) => x.id === id)?.name;

  const body = () => {
    if (tab === "waiting" && !g) {
      if (groups.isLoading) return <Skeleton lines={3} label={t("Loading the queue")} />;
      if (groups.isError) return <ErrorState heading={t("The queue could not be loaded")} retryLabel={t("Try again")} onRetry={() => void groups.refetch()} />;
      if (!gl.length) return <EmptyState heading={t("No proposed fixes are waiting")} body={t("New proposals appear after the next run.")} />;
      return (
        <DataTable label={t("Proposed fixes by rule")} rows={gl} rowKey={(x) => `${x.version_id}|${x.object_type}|${x.kind}`} onSelect={setG}
          columns={[
            { key: "o", label: t("Object"), render: (x) => <ObjChip code={x.object_type} /> },
            { key: "k", label: t("What it does"), render: (x) => groupTitle(x, templateName), sort: (x) => x.kind },
            { key: "n", label: t("Records"), render: (x) => x.records, sort: (x) => x.records, align: "end" },
            { key: "c", label: t("Confident"), render: (x) => `${x.confident}`, sort: (x) => x.confident, align: "end" },
            { key: "a", label: t("Confidence"), render: (x) => pct(x.avg_confidence), sort: (x) => x.avg_confidence, align: "end" },
          ]} />
      );
    }
    if (tab === "waiting" || tab === "approved") {
      const rows = props.data?.items ?? [];
      return (
        <>
          {g ? (
            <div className="mx-links">
              <Button variant="ghost" title={t("Back to every group of proposed fixes")} onClick={() => setG(null)}>{t("All groups")}</Button>
              <Button variant="primary" disabled={!can("approve")} title={can("approve") ? t("Approve every fix in this group with confidence {p} or more", { p: pct(g.threshold ?? DEFAULT_THRESHOLD) }) : roleReason("approve")} onClick={() => void run(() => approveGroup(g, g.threshold ?? DEFAULT_THRESHOLD), (r) => t("{n} fixes approved.", { n: r.approved_count })).then(done)}>{t("Approve the confident ones")}</Button>
              <Button disabled={!can("approve")} title={can("approve") ? t("Reject every fix in this group and give a reason") : roleReason("approve")} onClick={() => setReject({ group: g })}>{t("Reject the group")}</Button>
            </div>
          ) : null}
          {also ? <AlsoApplies name={also.name} data={also.p} onClose={() => setAlso(null)} /> : null}
          {props.isLoading ? <Skeleton lines={3} label={t("Loading the queue")} /> : props.isError ? <ErrorState heading={t("The queue could not be loaded")} retryLabel={t("Try again")} onRetry={() => void props.refetch()} /> : !rows.length ? <EmptyState heading={t("Nothing here")} body={t("Choose another view, or open the work queue.")} /> : (
            <DataTable label={t("Proposed fixes")} rows={rows} rowKey={(x) => x.id}
              columns={[
                { key: "o", label: t("Object"), render: (x) => <ObjChip code={x.object_type} /> },
                { key: "r", label: t("Record"), render: (x) => displayKey(x.record_key), sort: (x) => x.record_key },
                { key: "p", label: t("Proposed change"), render: (x) => <span data-testid="proposed-change" title={t("Suggested by Meridian from the cleaning engine")}>{proposedChange(x) || "–"}</span> },
                ...(tab === "waiting" ? [{ key: "v", label: t("Value to approve"), render: (x: CleaningItem) => (
                  <span className="mx-col">
                    {changedFields(x).map(([f, v]) => (
                      <Input key={f} data-testid="approve-value" value={edits[x.id]?.[f] ?? v} disabled={!can("approve")}
                        aria-label={`${f} ${fieldText(f)}`.trim()}
                        title={can("approve") ? `${f} ${fieldText(f)}: ${t("Suggested by Meridian from the cleaning engine")}. ${t("Change it before you approve if it is wrong.")}` : roleReason("approve")}
                        onChange={(e) => setEdits({ ...edits, [x.id]: { ...edits[x.id], [f]: e.target.value } })} />
                    ))}
                  </span>
                ) }] : []),
                { key: "c", label: t("Confidence"), render: (x) => pct(x.confidence), sort: (x) => x.confidence ?? 0, align: "end" },
                { key: "a", label: t("Action"), render: (x) => (
                  <span className="mx-links">
                    {tab === "waiting" ? <>
                      {(() => {
                        const ed = editedValues(x, edits[x.id]);
                        const changed = Object.keys(ed).length > 0;
                        const blank = Object.values(ed).some((v) => !v.trim());
                        const why = !can("approve") ? roleReason("approve") : blank ? t("Type a value to save it.") : undefined;
                        return (
                          <>
                            <Button variant="ghost" data-testid="approve-one" disabled={!!why} title={why ?? (changed ? t("Approve the value you typed instead of the proposed one") : t("Accept the proposed change for this record"))} onClick={() => void run(() => approveProposal(x.id, changed ? ed : undefined), () => (changed ? t("Edited value approved.") : t("Fix approved."))).then(done)}>{changed ? t("Approve edited value") : t("Approve")}</Button>
                            {changed ? <Button variant="ghost" title={t("Put Meridian's suggested value back in the box")} onClick={() => setEdits({ ...edits, [x.id]: {} })}>{t("Reset to suggestion")}</Button> : null}
                          </>
                        );
                      })()}
                      <Button variant="ghost" title={t("Show the other extensions and confirmed duplicates with the same defect")} onClick={() => void run(() => getCleaningPropagation(x.id), (p) => { setAlso({ name: displayKey(x.record_key), p }); return t("Linked fixes loaded."); })}>{t("Also applies")}</Button>
                      <Button variant="ghost" disabled={!can("approve")} title={can("approve") ? t("Reject the proposed change and give a reason") : roleReason("approve")} onClick={() => setReject({ id: x.id, domain: x.object_type })}>{t("Reject")}</Button>
                    </> : <Button variant="ghost" disabled={!can("apply")} title={can("apply") ? t("Write the approved change to the record") : roleReason("apply")} onClick={() => void run(() => applyProposal(x.id), () => t("Fix applied.")).then(done)}>{t("Apply")}</Button>}
                  </span>
                ) },
              ]} />
          )}
        </>
      );
    }
    if (tab === "applied") {
      const rows = applied.data?.items ?? [];
      return !rows.length ? <EmptyState heading={t("No fix is applied yet")} body={t("Apply a fix in the work queue to see it here.")} /> : (
        <DataTable label={t("Applied fixes")} rows={rows} rowKey={(x) => x.id}
          columns={[
            { key: "o", label: t("Object"), render: (x) => <ObjChip code={x.object_type} /> },
            { key: "r", label: t("Record"), render: (x) => x.record_key },
            { key: "d", label: t("Applied"), render: (x) => day(x.applied_at), sort: (x) => x.applied_at ?? "" },
            { key: "b", label: t("Roll back until"), render: (x) => day(x.rollback_deadline) },
            { key: "a", label: t("Action"), render: (x) => <Button variant="ghost" disabled={!can("apply")} title={can("apply") ? t("Put the value back as it was before the fix") : roleReason("apply")} onClick={() => void run(() => rollbackCleaning(x.id), () => t("Fix rolled back.")).then(done)}>{t("Roll back")}</Button> },
          ]} />
      );
    }
    if (tab === "plan") return <CleaningPlan />;
    if (tab === "dups") return <Dedup />;
    if (tab === "safety") {
      const s = safety.data;
      if (!s) return <Skeleton lines={3} label={t("Checking the values")} />;
      return (
        <>
          <KpiStrip label={t("Value checks")} cells={[
            { label: t("Checked"), value: formatInt(s.totals.checked) },
            { label: t("Safe"), value: formatInt(s.totals.safe) },
            { label: t("SAP would refuse"), value: formatInt(s.totals.reject) },
            { label: t("Not checked"), value: formatInt(s.totals.unknown) },
          ]} />
          {s.truncated ? <p className="mx-muted">{t("More fixes wait than were checked. Only the first are shown.")}</p> : null}
          {s.items.length ? (
            <DataTable label={t("Value checks")} rows={s.items} rowKey={(x) => `${x.id}:${x.field ?? ""}`}
              columns={[
                { key: "f", label: t("Field"), render: (x) => (x.field ? <FieldChip code={x.field} description={fieldText(x.field)} /> : t("n/a")) },
                { key: "v", label: t("Value"), render: (x) => x.value ?? "" },
                { key: "s", label: t("Verdict"), render: (x) => (x.verdict === "safe" ? t("Safe") : x.verdict === "reject" ? t("SAP would refuse") : t("Not checked")), sort: (x) => x.verdict },
                { key: "w", label: t("Why"), render: (x) => x.reasons.join(" ") },
              ]} />
          ) : null}
        </>
      );
    }
    if (tab === "metrics") {
      const m = metrics.data?.metrics ?? [];
      return !m.length ? <EmptyState heading={t("No weekly numbers yet")} body={t("Numbers appear here after the first full week of work.")} /> : (
        <DataTable label={t("Weekly numbers")} rows={m} rowKey={(x) => `${x.period}|${x.object_type}`}
          columns={[
            { key: "p", label: t("Week"), render: (x) => day(x.period), sort: (x) => x.period },
            { key: "o", label: t("Object"), render: (x) => <ObjChip code={x.object_type} /> },
            { key: "d", label: t("Detected"), render: (x) => x.detected, align: "end" },
            { key: "a", label: t("Approved"), render: (x) => x.approved, align: "end" },
            { key: "j", label: t("Rejected"), render: (x) => x.rejected, align: "end" },
            { key: "p2", label: t("Applied"), render: (x) => x.applied, align: "end" },
            { key: "r", label: t("Rolled back"), render: (x) => x.rolled_back, align: "end" },
          ]} />
      );
    }
    if (tab === "audit") {
      const a = audit.data?.items ?? [];
      return !a.length ? <EmptyState heading={t("No decision is logged yet")} body={t("A decision appears here once a person makes one.")} /> : (
        <DataTable label={t("Decision log")} rows={a} rowKey={(x) => x.id}
          columns={[
            { key: "d", label: t("When"), render: (x) => day(x.created_at), sort: (x) => x.created_at },
            { key: "a", label: t("Action"), render: (x) => x.action },
            { key: "u", label: t("By"), render: (x) => x.actor_name ?? t("The scheduler") },
            { key: "r", label: t("Record"), render: (x) => x.record_key ?? "" },
          ]} />
      );
    }
    return (
      <div className="mx-links">

        {(opts.data?.statuses ?? [{ value: "approved", count: 0 }]).map((s) => (
          <ExportMenu key={s.value} label={t("Export {status} ({n})", { status: s.value, n: s.count })} formats={EXPORT_FORMATS.map((f) => ({ id: f, label: f.toUpperCase() }))} disabled={!can("export")} tip={can("export") ? undefined : roleReason("export")} onExport={(f) => exportCleaning(f as ExportFormat, s.value)} />
        ))}
      </div>
    );
  };

  const items = [
    { id: "waiting", label: t("Waiting"), badge: groups.data ? String(groups.data.records) : undefined }, { id: "approved", label: t("Approved") }, { id: "applied", label: t("Applied") },
    { id: "plan", label: t("Plan") }, { id: "dups", label: t("Duplicates") }, { id: "safety", label: t("Safety") }, { id: "metrics", label: t("Numbers") }, { id: "audit", label: t("Audit") }, { id: "export", label: t("Export") },
  ];
  return (
    <Card title={t("Cleaning queue")} sub={t("Proposed fixes wait for a second person to approve them.")}>
      <Tabs idBase="mx-cq" label={t("Cleaning queue views")} items={items} value={tab} onChange={(v) => { setTab(v); setG(null); }} />
      <div id={`mx-cq-panel-${tab}`} role="tabpanel" aria-labelledby={`mx-cq-tab-${tab}`}>{body()}</div>
      <Confirm open={!!reject} title={t("Reject the fix")} confirmLabel={t("Reject")} cancelLabel={t("Cancel")} danger
        onCancel={() => { setReject(null); setReason(""); }}
        onConfirm={() => { const r = reject; if (!r || !reason.trim()) return; const why = reason.trim(); setReject(null); setReason(""); void run(async () => { if (r.group) await rejectGroup(r.group, why); else { await rejectProposal(r.id as string, why); if (teach && can("ai_feedback") && r.domain) await sendAiFeedback(r.id as string, r.domain, why); } }, () => t("Rejected.")).then(done); }}>
        <Field label={t("Why is it rejected?")}><Input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        {reason.trim() ? null : <p className="mx-muted" role="status">{t("A reason is required.")}</p>}
        {reject?.id && can("ai_feedback") ? <Toggle label={t("Teach Aletheia from this rejection")} checked={teach} onChange={setTeach} /> : null}
      </Confirm>
    </Card>
  );
}
