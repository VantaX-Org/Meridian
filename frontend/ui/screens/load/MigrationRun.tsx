"use client";

import { roleReason } from "@/lib/permissions";
import { formatInt } from "@/lib/format";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { useFixture } from "@/lib/api/v2/fixture";
import {
  acceptReconciliation, deleteMigrationRun, downloadRealignment, exportDryRunReport, exportLoadFiles, exportMigrationFindings, exportReconciliation,
  extractMigrationTarget, getLoadEvents, getMigrationFindings, startReconciliation, type GapGroup, type LoadEvent, type MigrationFinding,
} from "@/lib/api/v2/migration";
import { useDecideLoad, useLoadApproval, useLoadSimulation } from "@/lib/api/next/load";
import { ActionMenu, Button, Card, Confirm, DataTable, DqsTriple, EmptyState, FieldChip, Input, PageHeader, Select, SeverityPill, StatTile, Tabs, useAletheiaScope, useToast, type Severity, ExportMenu } from "@/ui/kit";
import { gapText, labelText } from "@/lib/v2/labels";
import { Gate, humanize, pct, useHref, Verdict, when, useBack } from "./common";
import { useCan } from "@/ui/screens/admin/common";
import { invalidateLoad, useRecon, useRecords, useRun } from "./hooks";
import { ShadowLoad, MessageCode } from "./ShadowLoad";
import { useEvidenceColumn } from "./EvidenceColumn";
import { KeyMappingBlock } from "./KeyMappingBlock";
import { ReconRecords, TargetWorkbook, ValueMapping } from "./RunExtras";
import { CockpitLoad } from "./CockpitLoad";
import { S4CloudLoad } from "./S4CloudLoad";
import { FieldglassLoad } from "./FieldglassLoad";
import { CloudFileLoad } from "./CloudFileLoad";
import { getSystemsExtended } from "@/lib/api/v2/runs";
import { modeLabel } from "./MigrationRuns";
import { displayKey } from "@/lib/v2/work";
import { useCrumbs, Flow } from "@/ui/screens/flow";

const sevLabel = (s: string): string => (s === "critical" ? t("Critical") : s === "high" ? t("High") : s === "medium" ? t("Medium") : s === "low" ? t("Low") : humanize(s));
const Sev = ({ s }: { s: string }) => <SeverityPill sev={s as Severity} label={sevLabel(s)} />;

/** One migration run: gaps, findings, load simulation, reconciliation, records, four-eyes approval and load files. */
export function MigrationRun({ id }: { id: string }) {
  useInterfaceLang();
  const back = useBack("/load/runs", t("Back to migration runs"));
  const q = useRun(id);
  const href = useHref();
  const router = useRouter();
  const qc = useQueryClient();
  const toast = useToast();
  const [tab, setTab] = useState("gaps");
  const [del, setDel] = useState(false);
  const run = q.data?.run;
  const gaps = q.data?.gap_breakdown ?? [];
  const recon = useRecon(id);
  const bad = () => toast(t("The action failed"), "bad");
  const extract = useMutation({ mutationFn: () => extractMigrationTarget(id), onSuccess: () => { toast(t("Target extraction started"), "info"); invalidateLoad(qc); }, onError: bad });
  const remove = useMutation({ mutationFn: () => deleteMigrationRun(id), onSuccess: () => { invalidateLoad(qc); router.push(href("/load/runs")); }, onError: bad });
  const dry = run?.mode === "s4_dry_run";
  const fx = useFixture();
  const systems = useQuery({ queryKey: ["v2", "systems", fx], queryFn: getSystemsExtended, staleTime: 30000, enabled: tab === "stage" });
  const destType = (systems.data ?? []).find((x) => x.id === run?.dest_system_id)?.system_type;

  useAletheiaScope({
    key: `load/run/${id}`,
    label: t("Asking about run {run}", { run: id }),
    suggestions: [t("What blocks this run most?")],
    answer: () => {
      const g = [...gaps].sort((a, b) => b.records - a.records)[0];
      return g ? { text: t("{n} records are affected by {gap} in {module}.", { n: g.records, gap: humanize(gapText(g.gap_type)), module: g.module }), evidence: [`${g.module} ${humanize(gapText(g.gap_type))} ${g.records}`] } : { text: t("No gaps are recorded for this run."), evidence: [] };
    },
  });

  const crumbs = useCrumbs();
  return (
    <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the run")} page>
      <PageHeader crumbs={crumbs("load", t("Run {run}", { run: id }), { label: t("Migration runs"), href: href("/load/runs") })} stepper={<Flow label={t("Migration run")} at={run?.readiness_verdict ? 3 : 2} steps={[t("Analyse"), t("Extract the target"), t("Review the gaps"), t("Decide")]}
        states={run?.status === "failed" ? { 1: "error" } : run?.readiness_verdict === "no-go" ? { 3: "blocked" } : undefined}
        hints={run?.status === "failed" ? { 1: run.error_detail ? t("Failed: {why}. Extract the target again.", { why: run.error_detail }) : t("The extract failed. Extract the target again.") }
          : run?.readiness_verdict === "no-go" ? { 3: t("{n} records blocked. Draft a fix batch, then run again.", { n: formatInt(run.records_blocked ?? 0) }) } : undefined} />} back={back}
        title={t("Run {run}", { run: id })}
        context={run ? `${modeLabel(run.mode)}, ${run.modules.map(humanize).join(", ")}` : ""}
        actions={<>
          {run?.dest_system_id ? <Button variant="primary" onClick={() => extract.mutate()} disabled={extract.isPending} title={extract.isPending ? t("Working…") : undefined}>{t("Extract the target")}</Button> : null}
          <ExportMenu label={t("Realignment report")} tip={t("Download the configuration realignment report: unmapped values and applied mappings")}
            formats={[{ id: "xlsx", label: t("Excel workbook") }, { id: "pdf", label: t("PDF report") }]} onExport={(f) => downloadRealignment(id, f as "xlsx" | "pdf")} />
          <ActionMenu label={t("More actions")} items={[{ id: "del", label: t("Delete run"), danger: true, onClick: () => setDel(true) }]} />
        </>}
      />
      <div className="mx-col">
      {run ? (
        <dl className="mx-tiles">
          <StatTile label={t("Verdict")} value={<Verdict v={run.readiness_verdict} />} note={labelText(run.status)} />
          <StatTile label={t("Score")} value={pct(run.readiness_score)} bar={run.readiness_score ?? undefined} note={t("Load readiness")} />
          <StatTile label={t("Records")} value={formatInt(run.records_total ?? 0)} note={`${t("Records blocked")}: ${formatInt(run.records_blocked ?? 0)}`} />
          <StatTile label={t("Critical findings")} value={run.critical_count ?? 0} note={t("{n} structural", { n: q.data?.structural_critical ?? 0 })} />
        </dl>
      ) : null}
      <Card title={t("Detail")}>
        <Tabs idBase="mx-run" label={t("Run detail")} value={tab} onChange={setTab} items={[
          { id: "gaps", label: t("Gaps"), badge: String(gaps.length) },
          { id: "findings", label: t("Findings") },
          { id: "sim", label: t("Load simulation") },
          { id: "values", label: t("Value mapping") },
          { id: "recon", label: t("Reconciliation") },
          { id: "records", label: t("Records") },
          { id: "approval", label: t("Approval") },
          { id: "files", label: t("Load files") },
          { id: "stage", label: t("Target load") },
          { id: "workbook", label: t("Target workbook") },
        ]} />
        <div id={`mx-run-panel-${tab}`} role="tabpanel">
          {tab === "gaps" ? <Gaps gaps={gaps} /> : null}
          {tab === "findings" ? <Findings id={id} modules={run?.modules ?? []} /> : null}
          {tab === "sim" ? <Simulation id={id} /> : null}
          {tab === "values" ? <>{Object.entries(run?.key_mapping ?? {}).map(([m, km]) => <KeyMappingBlock key={m} km={km} />)}<ValueMapping id={id} modules={run?.modules ?? []} /></> : null}
          {tab === "recon" ? <Recon id={id} q={recon} /> : null}
          {tab === "records" ? <Records id={id} /> : null}
          {tab === "approval" ? <Approval id={id} /> : null}
          {tab === "files" ? <Files id={id} dry={!!dry} /> : null}
          {tab === "stage" ? (
            <Gate loading={systems.isLoading} error={systems.isError} retry={() => void systems.refetch()} what={t("the target system")}>
              {run?.dest_system_id && (destType === "s4hana_cloud" || destType === "btp") ? <S4CloudLoad id={id} systemId={run.dest_system_id} btp={destType === "btp"} />
                : run?.dest_system_id && destType === "fieldglass" ? <FieldglassLoad id={id} systemId={run.dest_system_id} />
                : run?.dest_system_id && (destType === "ariba" || destType === "concur") ? <CloudFileLoad id={id} systemId={run.dest_system_id} kind={destType} />
                : <CockpitLoad id={id} />}
            </Gate>
          ) : null}
          {tab === "workbook" ? <TargetWorkbook versionId={run?.source_version_id ?? null} /> : null}
        </div>
      </Card>
      </div>
      <Confirm open={del} title={t("Delete run {run}?", { run: id })} confirmLabel={t("Delete run")} cancelLabel={t("Cancel")} danger onConfirm={() => remove.mutate()} onCancel={() => setDel(false)} />
     
    </Gate>
  );
}

function Gaps({ gaps }: { gaps: GapGroup[] }) {
  if (!gaps.length) return <EmptyState heading={t("No gaps found")} body={t("Nothing is missing in the target. Continue to the next step.")} />;
  return (
    <DataTable<GapGroup>
      label={t("Gaps")}
      rows={gaps}
      rowKey={(g) => `${g.module}|${g.gap_type}|${g.severity}`}
      columns={[
        { key: "m", label: t("Object"), sort: (g) => g.module, render: (g) => <FieldChip code={g.module} description={humanize(g.module)} /> },
        { key: "g", label: t("Gap"), sort: (g) => g.gap_type, render: (g) => humanize(gapText(g.gap_type)) },
        { key: "s", label: t("Severity"), sort: (g) => g.severity, render: (g) => <Sev s={g.severity} /> },
        { key: "gr", label: t("Basis"), render: (g) => (g.grounded ? t("Measured on the target") : t("Provisional")) },
        { key: "r", label: t("Records"), align: "end", sort: (g) => g.records, render: (g) => formatInt(g.records) },
        { key: "f", label: t("Fields"), align: "end", sort: (g) => g.fields, render: (g) => g.fields },
      ]}
    />
  );
}

function Findings({ id, modules }: { id: string; modules: string[] }) {
  const fx = useFixture();
  const [module, setModule] = useState("");
  const [sev, setSev] = useState("");
  const [search, setSearch] = useState("");
  const f = { module: module || undefined, severity: sev || undefined, search: search || undefined, limit: 200 };
  const q = useQuery({ queryKey: ["ui", "load", fx, "findings", id, f], queryFn: () => getMigrationFindings(id, f) });
  return (
    <>
      <div className="mx-links">
        <Select aria-label={t("Object")} value={module} onChange={(e) => setModule(e.target.value)} options={[{ value: "", label: t("All objects") }, ...modules.map((m) => ({ value: m, label: `${m} ${humanize(m)}` }))]} />
        <Select aria-label={t("Severity")} value={sev} onChange={(e) => setSev(e.target.value)} options={[{ value: "", label: t("All severities") }, ...["critical", "high", "medium", "low"].map((s) => ({ value: s, label: sevLabel(s) }))]} />
        <Input aria-label={t("Search findings")} placeholder={t("Search findings")} value={search} onChange={(e) => setSearch(e.target.value)} />
        <ExportMenu label={t("Export findings")} formats={[{ id: "xlsx", label: t("Excel workbook") }]} onExport={() => exportMigrationFindings(id, f)} />
      </div>
      <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the findings")}>
        {q.data?.items.length ? (
          <DataTable<MigrationFinding>
            label={t("Findings")}
            rows={q.data.items}
            rowKey={(r) => `${r.module}|${r.record_key}|${r.source_field}|${r.gap_type}|${r.target_field}`}
            columns={[
              { key: "m", label: t("Object"), render: (r) => <FieldChip code={r.module} description={humanize(r.module)} /> },
              { key: "rec", label: t("Record"), render: (r) => <code className="mx-code">{r.record_key ? displayKey(r.record_key) : ""}</code> },
              { key: "sf", label: t("Source field"), render: (r) => (r.source_field ? <FieldChip code={r.source_field} description={r.source_table ?? undefined} /> : "") },
              { key: "sv", label: t("Source value"), render: (r) => r.source_value ?? "" },
              { key: "tf", label: t("Target field"), render: (r) => (r.target_field ? <FieldChip code={r.target_field} description={r.dest_table ?? undefined} /> : "") },
              { key: "g", label: t("Gap"), sort: (r) => r.gap_type, render: (r) => humanize(gapText(r.gap_type)) },
              { key: "s", label: t("Severity"), sort: (r) => r.severity, render: (r) => <Sev s={r.severity} /> },
              { key: "d", label: t("Detail"), render: (r) => r.detail ?? "" },
            ]}
          />
        ) : <EmptyState heading={t("No findings match")} body={t("Clear the filter to see every finding.")} />}
      </Gate>
    </>
  );
}

function Simulation({ id }: { id: string }) {
  const q = useLoadSimulation(id);
  const s = q.data;
  return (
    <>
    <ShadowLoad runId={id} />
    <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the load simulation")}>
      {s ? (
        <>
          <dl className="mx-tiles">
            <StatTile label={t("Would load")} value={formatInt(s.totals.would_load)} note={`${t("Release")}: ${s.release}`} />
            <StatTile label={t("Would fail")} value={formatInt(s.totals.would_fail)} note={t("{n} provisional", { n: s.totals.provisional })} />
            <StatTile label={t("Records")} value={formatInt(s.totals.records)} note={s.target_connected ? t("Target connected") : t("Target not connected")} />
          </dl>
          <DataTable
            label={t("Load objects")}
            rows={s.objects}
            rowKey={(o) => o.module}
            columns={[
              { key: "m", label: t("Object"), sort: (o) => o.module, render: (o) => <FieldChip code={o.module} description={o.label} /> },
              { key: "t", label: t("Target tables"), render: (o) => o.tables.map((x) => <FieldChip key={x} code={x} />) },
              { key: "r", label: t("Records"), align: "end", sort: (o) => o.records, render: (o) => formatInt(o.records) },
              { key: "l", label: t("Would load"), align: "end", sort: (o) => o.would_load, render: (o) => formatInt(o.would_load) },
              { key: "f", label: t("Would fail"), align: "end", sort: (o) => o.would_fail, render: (o) => formatInt(o.would_fail) },
              { key: "st", label: t("Structural"), align: "end", sort: (o) => o.structural, render: (o) => o.structural },
            ]}
          />
          <DataTable
            label={t("Why records would fail")}
            rows={s.groups}
            rowKey={(g) => `${g.module}|${g.dest_table}|${g.field}|${g.gap_type}`}
            columns={[
              { key: "t", label: t("Table"), render: (g) => <FieldChip code={g.dest_table} /> },
              { key: "f", label: t("Field"), render: (g) => <FieldChip code={g.field} description={g.field_text ?? undefined} /> },
              { key: "m", label: t("Message"), render: (g) => g.message },
              { key: "sv", label: t("Severity"), sort: (g) => g.severity, render: (g) => <Sev s={g.severity} /> },
              { key: "pr", label: t("Predictor"), render: (g) => (g.predictor ? <FieldChip code={g.predictor} /> : "") },
              { key: "em", label: t("Expected message"), render: (g) => (g.predictor ? <MessageCode m={g.expected_message ?? null} /> : "") },
              { key: "r", label: t("Records"), align: "end", sort: (g) => g.records, render: (g) => formatInt(g.records) },
              { key: "ct", label: t("Check table"), render: (g) => (g.check_table ? <FieldChip code={g.check_table} /> : "") },
              { key: "v", label: t("Top values"), render: (g) => g.values.slice(0, 3).map((v) => `${v.value ?? t("Empty")} (${v.records})`).join(", ") },
            ]}
          />
          {s.transports.length ? (
            <DataTable
              label={t("Values missing in the target check tables")}
              rows={s.transports}
              rowKey={(x) => `${x.module}|${x.check_table}|${x.field}`}
              columns={[
                { key: "ct", label: t("Check table"), render: (x) => <FieldChip code={x.check_table} description={x.check_table_text ?? undefined} /> },
                { key: "f", label: t("Field"), render: (x) => <FieldChip code={x.field} description={x.field_text ?? undefined} /> },
                { key: "v", label: t("Missing values"), render: (x) => x.values.map((v) => `${v.value ?? t("Empty")} (${v.records})`).join(", ") },
                { key: "r", label: t("Records"), align: "end", sort: (x) => x.records, render: (x) => formatInt(x.records) },
              ]}
            />
          ) : null}
        </>
      ) : <EmptyState heading={t("No simulation for this run")} body={t("Run a simulation to see what the load would change.")} />}
    </Gate>
    </>
  );
}

function Recon({ id, q }: { id: string; q: ReturnType<typeof useRecon> }) {
  const qc = useQueryClient();
  const toast = useToast();
  const bad = () => toast(t("The action failed"), "bad");
  const start = useMutation({ mutationFn: () => startReconciliation(id), onSuccess: () => { toast(t("Reconciliation started"), "info"); invalidateLoad(qc); }, onError: bad });
  const can = useCan();
  const ok = can("approve");
  const accept = useMutation({ mutationFn: () => acceptReconciliation(id), onSuccess: () => { toast(t("Reconciliation accepted"), "good"); invalidateLoad(qc); }, onError: bad });
  const r = q.data;
  return (
    <>
      <div className="mx-links">
        <Button variant="primary" onClick={() => start.mutate()} disabled={start.isPending} title={start.isPending ? t("Working…") : undefined}>{t("Reconcile against the target")}</Button>
        {r?.status === "done" ? <Button onClick={() => accept.mutate()} disabled={!ok || !!r.accepted_at || accept.isPending} title={!ok ? roleReason("approve") : r.accepted_at ? t("This reconciliation is already accepted.") : accept.isPending ? t("Working…") : undefined}>{r.accepted_at ? t("Accepted") : t("Accept reconciliation")}</Button> : null}
        {r?.status === "done" ? <ExportMenu disabled={!can("export")} tip={can("export") ? undefined : roleReason("export")} label={t("Export reconciliation")} formats={[{ id: "xlsx", label: t("Excel workbook") }]} onExport={() => exportReconciliation(id)} /> : null}
      </div>
      <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the reconciliation")}>
        {r && r.status === "done" ? (
          <>
            <dl className="mx-tiles">
              <StatTile label={t("Expected")} value={formatInt(r.summary.expected ?? 0)} note={`${t("Found")}: ${formatInt(r.summary.found ?? 0)}`} />
              <StatTile label={t("Missing")} value={formatInt(r.summary.missing ?? 0)} note={`${t("Unexpected")}: ${formatInt(r.summary.unexpected ?? 0)}`} />
              <StatTile label={t("Real differences")} value={formatInt(r.summary.real_differences ?? 0)} note={`${t("Expected differences")}: ${formatInt(r.summary.expected_differences ?? 0)}`} />
            </dl>
            <DataTable
              label={t("Reconciled tables")}
              rows={r.tables}
              rowKey={(x) => x.table}
              columns={[
                { key: "t", label: t("Table"), render: (x) => <FieldChip code={x.table} description={x.description} /> },
                { key: "e", label: t("Expected"), align: "end", sort: (x) => x.expected, render: (x) => formatInt(x.expected) },
                { key: "f", label: t("Found"), align: "end", sort: (x) => x.found, render: (x) => formatInt(x.found) },
                { key: "m", label: t("Missing"), align: "end", sort: (x) => x.records_total.missing, render: (x) => x.records_total.missing },
                { key: "d", label: t("Differs"), align: "end", sort: (x) => x.records_total.differing, render: (x) => x.records_total.differing },
                { key: "u", label: t("Unexpected"), align: "end", sort: (x) => x.records_total.unexpected, render: (x) => x.records_total.unexpected },
              ]}
            />
            <DqsTriple
              nameOf={humanize}
              labels={{ source: t("Source DQS"), projected: t("Projected target DQS"), actual: t("Actual target DQS"), na: t("n/a"),
                reasonSourceToProjected: t("The projection applies the target rules to the source data."), reasonProjectedToActual: t("The target holds what was loaded, not the projection.") }}
              scores={r.scores.map((x) => ({ module: x.module, source: x.source, projected: x.projected, actual: x.actual,
                actual_reason: x.actual_reason === "no_target_analysis" ? t("The target has no analysis yet.") : x.actual_reason === "no_target_findings_for_module" ? t("The target analysis has no findings for this object.") : undefined }))}
            />
            <DataTable
              label={t("Scores by object")}
              rows={r.scores}
              rowKey={(x) => x.module}
              columns={[
                { key: "m", label: t("Object"), render: (x) => <FieldChip code={x.module} description={humanize(x.module)} /> },
                { key: "s", label: t("Source DQS"), align: "end", sort: (x) => x.source ?? -1, render: (x) => pct(x.source) },
                { key: "p", label: t("Projected target DQS"), align: "end", sort: (x) => x.projected ?? -1, render: (x) => pct(x.projected) },
                { key: "a", label: t("Actual target DQS"), align: "end", sort: (x) => x.actual ?? -1, render: (x) => pct(x.actual) },
                { key: "w", label: t("Why they differ"), render: (x) => x.reasons.slice(0, 3).map((y) => <FieldChip key={y.check_id} code={y.check_id} description={y.description ?? undefined} />) },
              ]}
            />
            <ReconRecords id={id} tables={r.tables} />
          </>
        ) : <EmptyState heading={r?.needs_target_extraction ? t("The target has no analysis yet. Extract it first.") : r?.error_detail ?? t("No reconciliation yet")} body={t("Extract the target, or run the reconciliation again.")} />}
      </Gate>
    </>
  );
}

function Records({ id }: { id: string }) {
  const [status, setStatus] = useState<"load_fail" | "load_ready">("load_fail");
  const q = useRecords(id, status);
  return (
    <>
      <Select aria-label={t("Record status")} value={status} onChange={(e) => setStatus(e.target.value as "load_fail" | "load_ready")} options={[{ value: "load_fail", label: t("Will not load") }, { value: "load_ready", label: t("Will load") }]} />
      <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the records")}>
        {q.data?.rows.length ? (
          <DataTable
            label={t("Records")}
            rows={q.data.rows}
            rowKey={(r) => `${r.module}|${r.record_key}`}
            columns={[
              { key: "m", label: t("Object"), render: (r) => <FieldChip code={r.module} description={humanize(r.module)} /> },
              { key: "k", label: t("Record"), render: (r) => <code className="mx-code">{displayKey(r.record_key)}</code> },
              { key: "t", label: t("Source table"), render: (r) => (r.source_table ? <FieldChip code={r.source_table} /> : "") },
              { key: "r", label: t("Reasons"), render: (r) => r.reasons.join("; ") },
            ]}
          />
        ) : <EmptyState heading={t("No records in this state")} body={t("Choose another state to see its records.")} />}
      </Gate>
    </>
  );
}

function Approval({ id }: { id: string }) {
  const q = useLoadApproval(id);
  const decide = useDecideLoad(id);
  const ok = useCan()("approve");
  const toast = useToast();
  const [comment, setComment] = useState("");
  const a = q.data;
  const act = (decision: "approved" | "rejected") => decide.mutate({ decision, comment: comment || undefined }, { onSuccess: () => toast(decision === "approved" ? t("Load approved") : t("Load rejected"), "good"), onError: () => toast(t("The decision could not be saved. The preparer cannot decide."), "bad") });
  return (
    <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the approval")}>
      {a ? (
        <>
          <dl className="mx-tiles">
            <StatTile label={t("Prepared by")} value={a.preparer.name || t("Unknown")} note={when(a.first?.at)} />
            <StatTile label={t("Second approval")} value={a.second ? a.second.name : a.rejected ? t("Rejected") : t("Waiting")} note={when(a.second?.at ?? a.rejected?.at)} />
          </dl>
          {a.rejected?.comment ? <p className="mx-muted">{a.rejected.comment}</p> : null}
          {!a.second && !a.rejected ? (
            <div className="mx-links">
              <Input aria-label={t("Comment")} placeholder={t("Comment")} value={comment} onChange={(e) => setComment(e.target.value)} />
              <Button variant="primary" onClick={() => act("approved")} disabled={!ok || decide.isPending} title={!ok ? roleReason("approve") : decide.isPending ? t("Working…") : undefined}>{t("Approve load")}</Button>
              <Button variant="secondary" onClick={() => act("rejected")} disabled={!ok || decide.isPending} title={!ok ? roleReason("approve") : decide.isPending ? t("Working…") : undefined}>{t("Reject load")}</Button>
            </div>
          ) : null}
        </>
      ) : null}
    </Gate>
  );
}

function Files({ id, dry }: { id: string; dry: boolean }) {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["ui", "load", fx, "events"], queryFn: getLoadEvents });
  const rows = (q.data?.items ?? []).filter((e) => e.run_id === id);
  const ev = useEvidenceColumn(id);
  return (
    <>
      <div className="mx-links">
        <ExportMenu label={t("Download load files")} formats={[{ id: "xlsx", label: t("Excel load file") }, { id: "csv", label: t("CSV load files") }]} onExport={(f) => exportLoadFiles(id, f as "xlsx" | "csv")} />
        {dry ? <ExportMenu label={t("Download dry-run report")} formats={[{ id: "xlsx", label: t("Excel workbook") }, { id: "pdf", label: t("PDF report") }]} onExport={(f) => exportDryRunReport(id, f as "xlsx" | "pdf")} /> : null}
      </div>
      <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the load files")}>
        {rows.length ? (
          <DataTable<LoadEvent>
            label={t("Files handed over")}
            rows={rows}
            rowKey={(e) => e.id}
            columns={[
              { key: "f", label: t("File"), render: (e) => e.filename },
              { key: "fmt", label: t("Format"), render: (e) => humanize(e.export_format) },
              { key: "n", label: t("Records"), align: "end", sort: (e) => e.record_count, render: (e) => formatInt(e.record_count) },
              { key: "m", label: t("Objects"), render: (e) => e.modules.map((m) => <FieldChip key={m} code={m} description={humanize(m)} />) },
              { key: "w", label: t("Wave"), render: (e) => e.wave_name ?? "" },
              { key: "by", label: t("Handed over by"), render: (e) => e.exported_by_label ?? "" },
              { key: "at", label: t("Date"), sort: (e) => e.exported_at ?? "", render: (e) => when(e.exported_at) },
              ...(ev.off ? [] : [{ key: "ev", label: t("Evidence"), render: (e: LoadEvent) => ev.cell(e.id) }]),
            ]}
          />
        ) : <EmptyState heading={t("No load file handed over yet")} body={t("Hand over the load file to see it here.")} />}
      </Gate>
      {ev.sheet}
    </>
  );
}
