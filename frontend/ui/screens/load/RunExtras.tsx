"use client";

import { formatInt } from "@/lib/format";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ruleText, type KeyedText } from "@/lib/v2/rule-text";
import { t } from "@/lib/v2/i18n";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import {
  checkFilledStaging, checkTargetWorkbook, downloadCockpitFile, exportTargetWorkbook, getReconciliationRecords, getStagingDryRun, loadFilledStaging, loadStaging, startStagingLoad, getValueCandidates, getValueMap, saveValueMap,
  type MoveCheck, type MoveChoice, type StagingReconcile, type MoveFinding, type MovePrerequisite, type ReconKind, type ReconRecord, type LiveStagingPath, type StagingCheck, type StagingPath, type StagingReport, type StagingResult, type ReconTable, type WorkbookFormat, type WorkbookHeldRow, type WorkbookReport,
} from "@/lib/api/v2/migration";
import { errorSentence } from "@/lib/api/v2/client";
import { Badge, Button, CitedText, Confirm, DataTable, EmptyState, ExportMenu, Field, FieldChip, FileDrop, Input, Select, Stepper, StatTile, Toggle, useToast } from "@/ui/kit";
import { sevLabel, sevOf } from "@/ui/screens/work/shared";
import { IntelFindingCard, moveCheckId } from "@/ui/screens/work/findingIntel";
import { useCan } from "@/ui/screens/admin/common";
import { Gate, humanize } from "./common";
import { invalidateLoad } from "./hooks";
import { useMoveText } from "@/lib/v2/i18n/move";
import { LoadMode, useLoadMode } from "./LoadMode";

/** Source values of one target field that have no target value yet, and the proposals that fill them. */
export function ValueMapping({ id, modules }: { id: string; modules: string[] }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan()("analyse");
  const [mdl, setMdl] = useState(modules[0] ?? "");
  const [field, setField] = useState("");
  const [asked, setAsked] = useState("");
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [ask, setAsk] = useState(false);
  const cands = useQuery({ queryKey: ["ui", "load", fx, "candidates", id, asked], queryFn: () => getValueCandidates(id, asked), enabled: !!asked });
  const known = useQuery({ queryKey: ["ui", "load", fx, "valuemap", mdl || modules[0] || "", asked], queryFn: () => getValueMap(mdl || modules[0] || "", asked), enabled: !!asked });
  const entries = Object.entries(draft).filter(([, v]) => v.trim());
  const save = useMutation({
    mutationFn: () => saveValueMap(mdl || modules[0] || "", asked, entries.map(([source_value, target_value]) => ({ source_value, target_value: target_value.trim() }))),
    onSuccess: (r) => { toast(t("{n, plural, one {# value proposed} other {# values proposed}}. A second person approves them.", { n: r.saved }), "good"); setDraft({}); setAsk(false); invalidateLoad(qc); },
    onError: (e) => { setAsk(false); toast(errorSentence(e, t("The action failed")), "bad"); },
  });
  const pending = (known.data?.entries ?? []).filter((e) => e.status === "proposed").length;
  return (
    <>
      <div className="mx-links">
        <Field label={t("Object")}><Select value={mdl || modules[0] || ""} onChange={(e) => setMdl(e.target.value)} options={modules.map((m) => ({ value: m, label: `${m} ${humanize(m)}` }))} /></Field>
        <Field label={t("Target field")}><Input placeholder="MARA.MTART" value={field} onChange={(e) => setField(e.target.value)} /></Field>
        <Button onClick={() => { setAsked(field.trim().toUpperCase()); setDraft({}); }} disabled={!field.trim()} title={field.trim() ? undefined : t("Enter a field first.")}>{t("Find unmapped values")}</Button>
      </div>
      {!asked ? <EmptyState heading={t("Choose a target field")} body={t("Enter the target field to see the source values that still need a target value.")} /> : (
        <Gate loading={cands.isLoading} error={cands.isError} retry={() => void cands.refetch()} what={t("the unmapped values")}>
          {cands.data?.values.length ? (
            <>
              <DataTable<{ source_value: string; records: number }>
                label={t("Unmapped source values")}
                rows={cands.data.values}
                rowKey={(v) => v.source_value}
                columns={[
                  { key: "s", label: t("Source value"), sort: (v) => v.source_value, render: (v) => <code className="mx-code">{v.source_value}</code> },
                  { key: "r", label: t("Records"), align: "end", sort: (v) => v.records, render: (v) => formatInt(v.records) },
                  { key: "t", label: t("Target value"), render: (v) => <Input aria-label={t("Target value for {v}", { v: v.source_value })} value={draft[v.source_value] ?? ""} onChange={(e) => setDraft({ ...draft, [v.source_value]: e.target.value })} /> },
                ]}
              />
              <div className="mx-actions">
                <Button variant="primary" onClick={() => setAsk(true)} disabled={!can || !entries.length || save.isPending} title={can ? undefined : t("You need the analyse permission to propose value mappings")}>{t("Propose mappings")}</Button>
                {!can ? <span className="mx-muted">{t("You need the analyse permission to propose value mappings")}</span> : null}
                {pending ? <span className="mx-muted">{t("{n, plural, one {# proposal waits for a second person} other {# proposals wait for a second person}}", { n: pending })}</span> : null}
              </div>
            </>
          ) : <EmptyState heading={t("No unmapped values")} body={t("Every source value of {f} has a target value.", { f: asked })} />}
        </Gate>
      )}
      <Confirm open={ask} title={t("Propose {n, plural, one {# value mapping} other {# value mappings}} for {f}?", { n: entries.length, f: asked })} confirmLabel={t("Propose mappings")} cancelLabel={t("Cancel")} onConfirm={() => save.mutate()} onCancel={() => setAsk(false)}>
        <p>{t("Nothing is loaded. Each mapping stays a proposal until a different person approves it in the value map.")}</p>
        <ul>{entries.map(([s, v]) => <li key={s}><code className="mx-code">{s}</code> {"=>"} <code className="mx-code">{v}</code></li>)}</ul>
      </Confirm>
    </>
  );
}

const KINDS: ReconKind[] = ["missing", "differing", "unexpected"];
const kindLabel = (k: ReconKind) => (k === "missing" ? t("Missing") : k === "differing" ? t("Differing") : t("Unexpected"));
const PAGE = 50;

/** The missing, differing and unexpected records of the latest reconciliation, one table and kind at a time. */
export function ReconRecords({ id, tables }: { id: string; tables: ReconTable[] }) {
  const fx = useFixture();
  const [table, setTable] = useState("");
  const [kind, setKind] = useState("");
  const [real, setReal] = useState(false);
  const [offset, setOffset] = useState(0);
  const q = { table: table || undefined, kind: (kind || undefined) as ReconKind | undefined, real_only: real, offset, limit: PAGE };
  const r = useQuery({ queryKey: ["ui", "load", fx, "reconrecords", id, q], queryFn: () => getReconciliationRecords(id, q) });
  const reset = <T,>(set: (v: T) => void) => (v: T) => { set(v); setOffset(0); };
  const total = r.data?.total ?? 0;
  return (
    <>
      <div className="mx-links">
        <Field label={t("Table")}><Select value={table} onChange={(e) => reset(setTable)(e.target.value)} options={[{ value: "", label: t("All tables") }, ...tables.map((x) => ({ value: x.table, label: x.table }))]} /></Field>
        <Field label={t("Kind")}><Select value={kind} onChange={(e) => reset(setKind)(e.target.value)} options={[{ value: "", label: t("All kinds") }, ...KINDS.map((k) => ({ value: k, label: kindLabel(k) }))]} /></Field>
        <Toggle label={t("Real differences only")} checked={real} onChange={reset(setReal)} />
      </div>
      <Gate loading={r.isLoading} error={r.isError} retry={() => void r.refetch()} what={t("the reconciliation records")}>
        {r.data?.rows.length ? (
          <>
            {r.data.capped ? <p className="mx-muted">{t("Each table keeps at most {n} records per kind. The totals above are not capped.", { n: r.data.record_cap ?? 0 })}</p> : null}
            <DataTable<ReconRecord>
              label={t("Reconciliation records")}
              rows={r.data.rows}
              rowKey={(x) => `${x.kind}|${x.source_record ?? ""}|${x.key}|${x.field ?? ""}`}
              columns={[
                { key: "k", label: t("Kind"), render: (x) => kindLabel(x.kind) },
                { key: "s", label: t("Source record"), render: (x) => <code className="mx-code">{x.source_record ?? x.key}</code> },
                { key: "f", label: t("Field"), render: (x) => (x.field ? <FieldChip code={x.field} description={x.ddic?.description} /> : "") },
                { key: "e", label: t("Expected"), render: (x) => (x.withheld ? t("Withheld") : x.expected ?? "") },
                { key: "o", label: t("Found"), render: (x) => (x.withheld ? t("Withheld") : x.found ?? "") },
                { key: "c", label: t("Cause"), render: (x) => (x.cause ? humanize(x.cause) : "") },
              ]}
            />
            <div className="mx-actions">
              <Button onClick={() => setOffset(Math.max(0, offset - PAGE))} disabled={offset === 0} title={offset === 0 ? t("This is the first page.") : undefined}>{t("Previous")}</Button>
              <span className="mx-muted">{t("{from} to {to} of {total}", { from: offset + 1, to: Math.min(offset + PAGE, total), total: formatInt(total) })}</span>
              <Button onClick={() => setOffset(offset + PAGE)} disabled={offset + PAGE >= total} title={offset + PAGE >= total ? t("This is the last page.") : undefined}>{t("Next")}</Button>
            </div>
          </>
        ) : <EmptyState heading={t("No records match")} body={t("Change the table or kind to see other records.")} />}
      </Gate>
    </>
  );
}

/** Reads the new system's workbook against the run before anything is exported. Nothing is stored. */
export function TargetWorkbook({ versionId }: { versionId: string | null }) {
  const toast = useToast();
  const [file, setFile] = useState<File | null>(null);
  const load = useLoadMode();
  const [report, setReport] = useState<WorkbookReport | null>(null);
  const opts = load.opts;
  const check = useMutation({
    mutationFn: () => checkTargetWorkbook(versionId as string, file as File, opts),
    onSuccess: (r) => { setReport(r); toast(t("Workbook checked"), "good"); },
    onError: (e) => toast(errorSentence(e, t("The workbook could not be checked")), "bad"),
  });
  const step = report ? 2 : file ? 1 : 0;
  if (!versionId) return <EmptyState heading={t("This run has no source extraction")} body={t("The workbook is checked against the extraction a run read. Choose a run that has one.")} />;
  return (
    <>
      <Stepper label={t("Check a workbook")} current={step} steps={[{ id: "file", label: t("Choose the workbook") }, { id: "check", label: t("Check it") }, { id: "review", label: t("Review what is held") }]} />
      <FileDrop accept=".xlsx,.xlsm,.csv,.zip" label={t("The new system's workbook")} status={file ? file.name : t("Drop the workbook here or choose a file")} onFile={(f) => { setFile(f); setReport(null); }} />
      <div className="mx-links">
        <LoadMode load={load} />
        <Button variant="primary" onClick={() => check.mutate()} disabled={!file || check.isPending || !!load.why}
          title={!file ? t("Choose the workbook first.") : check.isPending ? t("The check is running.") : load.why || t("Read the workbook against this run. Nothing is stored.")}>{t("Check the workbook")}</Button>
      </div>
      <p className="mx-muted">{t("The check reads the workbook against this run. Nothing is stored and nothing is loaded.")}</p>
      {report ? (
        <>
          <dl className="mx-tiles">
            <StatTile label={t("Rows")} value={formatInt(report.summary.rows)} note={`${t("Ready")}: ${formatInt(report.summary.ready)}`} />
            <StatTile label={t("Held")} value={formatInt(report.summary.held)} note={`${t("Columns matched")}: ${report.summary.matched_columns} / ${report.summary.columns}`} />
            <StatTile label={t("Mandatory columns unmapped")} value={report.summary.mandatory_unmapped} note={`${t("Sheets filled")}: ${report.summary.filled_sheets} / ${report.summary.sheets}`} />
          </dl>
          <DataTable
            label={t("Workbook sheets")}
            rows={report.sheets}
            rowKey={(s) => s.name}
            columns={[
              { key: "n", label: t("Sheet"), sort: (s) => s.name, render: (s) => (s.table ? <FieldChip code={s.table} description={s.name} /> : s.name) },
              { key: "c", label: t("Columns matched"), align: "end", render: (s) => `${s.matched} / ${s.columns}` },
              { key: "r", label: t("Rows"), align: "end", sort: (s) => s.rows, render: (s) => formatInt(s.rows) },
              { key: "y", label: t("Ready"), align: "end", sort: (s) => s.ready, render: (s) => formatInt(s.ready) },
              { key: "h", label: t("Held"), align: "end", sort: (s) => s.held, render: (s) => formatInt(s.held) },
            ]}
          />
          {report.held.length ? (
            <DataTable<WorkbookHeldRow>
              label={t("Held rows")}
              rows={report.held}
              rowKey={(h) => `${h.sheet}|${h.record}|${h.field}`}
              columns={[
                { key: "s", label: t("Sheet"), render: (h) => h.sheet },
                { key: "r", label: t("Record"), render: (h) => <code className="mx-code">{h.record}</code> },
                { key: "f", label: t("Field"), render: (h) => <FieldChip code={h.field} /> },
                { key: "w", label: t("Reason"), render: (h) => humanize(h.reason) },
              ]}
            />
          ) : <EmptyState heading={t("No rows are held")} body={t("Every row of the workbook can be filled.")} />}
          {report.held_total > report.held.length ? <p className="mx-muted">{t("The first {n} held rows are shown of {total}.", { n: report.held.length, total: formatInt(report.held_total) })}</p> : null}
          <div className="mx-links">
            <ExportMenu label={t("Export the filled workbook")} count={report.summary.ready}
              summary={t("The run's data in the workbook's own columns. Held rows are named beside it with the reason.")}
              formats={[
                ...(report.format.same ? [{ id: "source", label: t("As uploaded"), hint: t("The workbook's own layout, ready for its load tool") }] : []),
                { id: "xlsx", label: t("Excel workbook") },
                { id: "csv", label: t("CSV files"), hint: t("One file per sheet, in a zip") },
              ]}
              disabled={!!load.why} tip={load.why || undefined}
              onExport={(f) => exportTargetWorkbook(versionId, file as File, f as WorkbookFormat, report.format.written_as, opts)} />
          </div>
        </>
      ) : null}
    </>
  );
}

const issues = (c: StagingCheck): string[] => [
  ...c.missing_keys.map((k) => t("Key column {k} is missing", { k })),
  ...Object.entries(c.blank_keys).map(([k, n]) => t("{n} rows have no value in key {k}", { n, k })),
  ...Object.entries(c.too_long).map(([k, n]) => t("{n} values are too long for {k}", { n, k })),
  ...(c.tab_or_newline_values ? [t("{n} values hold a tab or a line break", { n: c.tab_or_newline_values })] : []),
  ...(c.rows_over_512 ? [t("{n} rows are wider than 512 characters", { n: c.rows_over_512 })] : []),
  ...Object.entries(c.numc_not_digits ?? {}).map(([k, n]) => t("{n} values of numeric text field {k} are not digits", { n, k })),
  ...Object.entries(c.not_null_blank ?? {}).map(([k, n]) => t("{n} rows leave {k} blank, and the column takes no blank and has no default", { n, k })),
];
/** What a direct SQL write fills in by itself (KBA 3588725): blanks as the column default or initial value, numeric text padded. */
const filledIn = (c: StagingCheck): string[] => [
  ...Object.entries(c.defaults ?? {}).map(([k, n]) => t("{n} blanks in {k} are written as its default", { n, k })),
  ...Object.entries(c.numc_padded ?? {}).map(([k, n]) => t("{n} values of {k} get leading zeros", { n, k })),
];

/** What the target's own rules found on a table: errors block its load, warnings do not. */
const targetCell = (c: StagingCheck): string =>
  c.target_errors === undefined ? "" : [
    c.target_errors ? t("{n, plural, one {# record fails} other {# records fail}}", { n: c.target_errors }) : "",
    c.target_warnings ? t("{n, plural, one {# warning} other {# warnings}}", { n: c.target_warnings }) : "",
  ].filter(Boolean).join("; ") || t("Pass");

/** Staging load into the target's Migration Cockpit tables: dry-run checks (the staging tables and the target's own
 * rules), test run, confirmed load, row counts. ``filled``: a filled collection workbook loaded in place of the run's
 * cleaned tables, through the same checks and the same approval. */
/**
 * The dry run, test run and load of one staging path. ``cockpit_file`` checks the filled workbook against the project's
 * Cockpit template only (nothing is read from or written to SAP) and hands it off as the Cockpit's own file; the live
 * paths (``hana_sql``, ``function_module``) check against the target's staging tables and load after a second user's
 * approval of exactly these rows or this workbook.
 */
export function StagingLoad({ id, filled = null, migrationObject, move, onLoaded, path = "hana_sql", template = null, staged = null }: {
  id: string; filled?: File | null; migrationObject?: string; move?: MoveChoice; onLoaded?: () => void; path?: StagingPath; template?: File | null;
  /** The screen's own read-back of the staging tables (Reconcile below), so this card and that one tell the same story. */
  staged?: StagingReconcile | null;
}) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan()("apply");
  const [ask, setAsk] = useState(false);
  const [last, setLast] = useState<StagingReport | null>(null);
  const fileKey = filled ? `${filled.name}|${filled.size}|${filled.lastModified}` : "";
  const tplKey = template ? `${template.name}|${template.size}|${template.lastModified}` : "";
  const handoff = path === "cockpit_file";
  const live: LiveStagingPath | undefined = handoff ? undefined : path;
  const canExport = useCan()("export");
  const dry = useQuery({
    queryKey: ["load", fx, "staging", id, migrationObject ?? "", fileKey, move?.pack ?? "", move?.object ?? "", path, handoff ? tplKey : ""],
    // every dry run keeps its sha256 on the run (the workbook's bytes, or the rows): the approval panel reads it again
    queryFn: () => (filled ? checkFilledStaging(id, filled, migrationObject, move, path, handoff ? template : undefined)
      : getStagingDryRun(id, migrationObject, move, live)).then((r) => { void invalidateLoad(qc); return r; }),
    retry: false, enabled: !handoff || (!!filled && !!template),
  });
  const hand = useMutation({
    mutationFn: () => downloadCockpitFile(id, filled as File, template as File),
    onSuccess: (name) => { toast(t("Saved {name}. Upload it in the Migration Cockpit.", { name }), "good"); onLoaded?.(); },
    onError: (e) => toast(errorSentence(e, t("The Cockpit file could not be built")), "bad"),
  });
  const bad = (e: unknown) => toast(errorSentence(e, t("The staging load failed")), "bad");
  const moveBody = move?.pack ? { pack: move.pack, move_object: move.object || undefined } : {};
  // the approved payload the dry run kept: the workbook's bytes, or the run's rows
  const approvedSha = filled ? dry.data?.workbook?.sha256 : dry.data?.rows_sha256;
  const go = useMutation({
    // a test run answers at once; the real load is a worker job, polled until it finishes
    mutationFn: (testrun: boolean) => (testrun
      ? (filled ? loadFilledStaging(id, filled, true, migrationObject, move, live)
        : startStagingLoad(id, { testrun: true, migration_object: migrationObject, path: live, ...moveBody }))
      : loadStaging(id, approvedSha ?? "", { path: live, migration_object: migrationObject, ...moveBody })),
    onSuccess: (r, testrun) => {
      setLast(r); setAsk(false);
      toast(testrun ? t("Test run finished") : r.status === "stopped" ? t("The staging load stopped; see the results below.") : t("Staging load finished"), r.status === "stopped" ? "bad" : "info");
      if (!testrun && r.results?.some((x) => x.status === "written")) onLoaded?.();
      void qc.invalidateQueries({ queryKey: ["load", fx, "staging", id] }); invalidateLoad(qc);
    },
    onError: (e) => { setAsk(false); bad(e); },
  });
  const rep = last ?? dry.data;
  const results: StagingResult[] = last?.results ?? [];
  const why = can ? undefined : t("Your role cannot load into the staging tables.");
  const blocked = !rep?.ok;
  const written = results.filter((x) => x.status === "written").reduce((n, x) => n + (x.rows ?? 0), 0);
  if (handoff && !(filled && template)) {
    return <EmptyState heading={t("Drop the filled workbook and the Cockpit template")} body={t("The Cockpit file is the project's own template with the approved workbook's rows written in. Both files are needed; nothing is read from SAP.")} />;
  }
  const handWhy = !canExport ? t("Your role cannot export files.") : blocked ? t("Fix the checks below first.") : hand.isPending ? t("Working…") : t("Needs a second user's approval of this workbook for this target.");
  return (
    <>
      {handoff ? (
        <div className="mx-links">
          <span title={handWhy}>
            <Button variant="primary" onClick={() => hand.mutate()} disabled={!canExport || blocked || hand.isPending}>{hand.isPending ? t("Working…") : t("Download the Cockpit file")}</Button>
          </span>
          <span className="mx-muted">{t("Upload it in the Migration Cockpit, then run Validate, Simulate and Execute there.")}</span>
        </div>
      ) : (
      <div className="mx-links">
        <span title={why ?? (blocked ? t("Fix the checks below first.") : undefined)}>
          <Button onClick={() => go.mutate(true)} disabled={!can || blocked || go.isPending}>{t("Test run")}</Button>
        </span>
        <span title={why ?? (blocked ? t("Fix the checks below first.") : filled ? t("Needs a second user's approval of this workbook.") : t("Needs a second user's approval of these records."))}>
          <Button variant="primary" onClick={() => setAsk(true)} disabled={!can || blocked || go.isPending || !approvedSha}>{t("Load into staging")}</Button>
        </span>
        {go.isPending && go.variables === false ? <span role="status" className="mx-muted">{t("Loading into staging: the job runs on the server and this page follows it.")}</span> : null}
      </div>
      )}
      <Gate loading={dry.isLoading} error={dry.isError} retry={() => void dry.refetch()} what={t("the staging checks")}>
        {rep ? (
          <>
            {blocked ? <p role="status" className="mx-muted">{rep.move?.consistency?.errors ? t("The pack's consistency checks block the load: {n, plural, one {# record fails} other {# records fail}}. Fix them in the source and run the checks again.", { n: rep.move.consistency.errors }) : t("Fix the checks below first.")}</p> : null}
            <dl className="mx-tiles">
              <StatTile label={t("Tables checked")} value={formatInt(rep.checks.length)} note={`${t("Ready")}: ${formatInt(rep.checks.filter((c) => c.ok).length)}`} />
              <StatTile label={t("Rows written")} value={formatInt(written)} note={results.length ? `${t("Tables")}: ${formatInt(results.length)}` : t("Nothing loaded yet")} />
              <StatTile label={t("Found in staging")} value={staged ? formatInt(staged.summary.found) : t("Not yet")} note={staged ? `${t("Missing")}: ${formatInt(staged.summary.missing)}` : t("Reconcile the load below to read the staging tables back")} />
            </dl>
            <DataTable<StagingCheck>
              label={t("Staging checks")}
              rows={rep.checks}
              rowKey={(c) => c.table}
              columns={[
                { key: "t", label: t("Table"), render: (c) => <FieldChip code={c.table} /> },
                { key: "s", label: t("Staging table"), render: (c) => <FieldChip code={c.staging_table} /> },
                { key: "r", label: t("Rows"), align: "end", sort: (c) => c.rows, render: (c) => formatInt(c.rows) },
                { key: "g", label: t("Target rules"), render: (c) => targetCell(c) },
                { key: "o", label: t("Check"), render: (c) => (c.ok ? t("Ready") : issues(c).join("; ") || (c.target_errors ? t("Fails the target's rules") : t("Not ready"))) },
              ]}
            />
            {rep.target_rules && !rep.target_rules.rules ? <p className="mx-muted">{rep.target_rules.note ? t("No target rules yet: generate them for the target. The staging checks still run.") : null}</p> : null}
            {rep.target_rules?.stale ? <p className="mx-muted">{t("The target rules are older than the target's dictionary: generate them again.")}</p> : null}
            {rep.target_rules?.not_run ? <p className="mx-muted">{t("{n, plural, one {# target rule did not run} other {# target rules did not run}}: its check table is not read from the target yet (its configuration sync).", { n: rep.target_rules.not_run })}</p> : null}
            {rep.checks.some((c) => c.target_rules?.length) ? (
              <>
              <h3 className="mx-part-h">{t("Target rule findings")}</h3>
              <DataTable<{ table: string; rule: string; records: number; severity: string; message?: string } & KeyedText>
                label={t("Target rule findings")}
                rows={rep.checks.flatMap((c) => (c.target_rules ?? []).map((x) => ({ ...x, table: c.table })))}
                rowKey={(x) => `${x.table}|${x.rule}`}
                columns={[
                  { key: "t", label: t("Table"), render: (x) => <FieldChip code={x.table} /> },
                  { key: "r", label: t("Rule"), render: (x) => <FieldChip code={x.rule} description={ruleText(x) || undefined} /> },
                  { key: "s", label: t("Blocks the load"), render: (x) => (x.severity === "high" ? t("Yes") : t("No")) },
                  { key: "n", label: t("Records"), align: "end", sort: (x) => x.records, render: (x) => formatInt(x.records) },
                ]}
              />
              </>
            ) : null}
            {rep.checks.some((c) => filledIn(c).length) ? (
              <details>
                <summary>{t("What the direct write fills in (KBA 3588725)")}</summary>
                <ul className="mx-muted">{rep.checks.flatMap((c) => filledIn(c).map((x) => <li key={`${c.table}|${x}`}><FieldChip code={c.staging_table} /> {x}</li>))}</ul>
              </details>
            ) : null}
            {rep.rows_sha256 ? <p className="mx-muted">{t("Records fingerprint")}: <code className="mx-code" title={rep.rows_sha256}>{rep.rows_sha256.slice(0, 12)}</code></p> : null}
            {rep.finish?.rolled_back ? <p role="alert" className="mx-muted">{t("A table failed, so every table of this load was rolled back. Nothing stays in staging.")}</p> : null}
            {rep.move ? <MoveFindings move={rep.move} /> : null}
            {results.length ? (
              <>
              <h3 className="mx-part-h">{t("Load results")}</h3>
              <DataTable<StagingResult>
                label={t("Load results")}
                rows={results}
                rowKey={(x) => x.table}
                columns={[
                  { key: "t", label: t("Staging table"), render: (x) => <FieldChip code={x.table} /> },
                  { key: "s", label: t("Status"), render: (x) => humanize(x.status) },
                  { key: "r", label: t("Rows"), align: "end", render: (x) => formatInt(x.rows ?? 0) },
                  { key: "m", label: t("Messages"), render: (x) => (x.messages ?? []).map((m) => m.message).filter(Boolean).slice(0, 3).join("; ") || (x.reason ? humanize(x.reason) : "") },
                ]}
              />
              </>
            ) : null}
            {rep.status === "skipped" ? <EmptyState heading={t("Held back by the sandbox")} body={t("Nothing was written to the target.")} /> : null}
          </>
        ) : null}
      </Gate>
      <Confirm open={ask} title={t("Load into staging?")}
        confirmLabel={t("Load into staging")} cancelLabel={t("Cancel")} onConfirm={() => { setAsk(false); go.mutate(false); }} onCancel={() => setAsk(false)}>
        {filled ? t("Writes every checked table of the workbook into the target's staging tables after a test run. It needs the approval of this exact file.") : t("Writes every checked table into the target's staging tables after a test run. It needs a second user's approval of these exact records.")}
        {path === "hana_sql" ? ` ${t("All tables go in one transaction: if one fails, none stays.")}` : ` ${t("Legacy path: tables already written stay written if a later one fails.")}`}
      </Confirm>
    </>
  );
}

/** A move slice's part of the dry run: the pack's consistency findings as the finding card every finding takes
 * (severity, check, reach over the rows checked, why it matters, fix, source, failing keys), errors blocking the load
 * the same way the target rules do; what became record issues; and the prerequisites the chosen object still misses. */
const KEYS_SHOWN = 5;
const DIMENSION: Record<MoveFinding["dimension"], () => string> = {
  completeness: () => t("Completeness"), validity: () => t("Validity"), consistency: () => t("Consistency"),
  accuracy: () => t("Accuracy"), uniqueness: () => t("Uniqueness"), timeliness: () => t("Timeliness"),
};
/** A finding's title in sentence case: the slices write some as a lower-case phrase. */
const sentence = (s: string) => s.charAt(0).toLocaleUpperCase() + s.slice(1);
const preNames = (mt: ReturnType<typeof useMoveText>, p: MovePrerequisite) => p.names.map((n, i) => mt(`object.${p.objects[i] ?? ""}`, n)).join(", ");
function MoveFindings({ move }: { move: MoveCheck }) {
  const fx = useFixture();
  const mt = useMoveText();
  const c = move.consistency;
  const issues = move.issues;
  return (
    <>
      {move.missing_prerequisites.length ? (
        <div role="alert" className="mx-muted">
          <p>{t("{n, plural, one {# prerequisite is not loaded into this target yet. Load it first} other {# prerequisites are not loaded into this target yet. Load them first}}, or the Cockpit's Execute fails on the missing records.", { n: move.missing_prerequisites.length })}</p>
          <ul>{move.missing_prerequisites.map((p) => <li key={p.objects.join("|")}><strong>{preNames(mt, p)}</strong>: <CitedText text={mt(p.via_id, p.via)} /></li>)}</ul>
        </div>
      ) : null}
      {c === null ? <p className="mx-muted">{t("The pack's consistency checks run on the run's cleaned tables, not on a filled workbook.")}</p>
        : c.findings.length ? (
          <>
            <h3 id="mx-move-findings" className="mx-part-h">{t("Consistency findings of the pack")}</h3>
            <p className="mx-muted">{t("{n, plural, one {# consistency check ran} other {# consistency checks ran}} on {rows} rows: {p}% pass.", { n: c.checks ?? 0, rows: formatInt(c.rows_checked), p: c.pass_rate })}</p>
            <ul className="mx-findings" aria-labelledby="mx-move-findings">
              {c.findings.map((f) => (
                <li key={`${f.table}|${f.id}|${f.level}`}>
                  <IntelFindingCard versionId={issues?.status === "written" ? issues.version_id : null} checkId={moveCheckId(f.message_id, f.id, f.table)}
                    id={f.id} sev={sevOf(f.severity)} sevLabel={sevLabel(f.severity)} title={sentence(mt(`${f.message_id}.message`, f.message, f.message_vars))}
                    flag={f.level === "error" ? <Badge tone="stop">{t("Blocks the load")}</Badge> : <Badge tone="watch">{t("Warning")}</Badge>}
                    reach={t("{a} of {b} rows fail ({p}% pass)", { a: formatInt(f.failed), b: formatInt(f.checked), p: f.pass_rate })}
                    facts={[
                      { label: t("Why it matters"), value: <CitedText text={mt(`${f.message_id}.why`, f.why_it_matters)} /> },
                      { label: t("Fix"), value: <CitedText text={mt(`${f.message_id}.fix`, f.fix)} /> },
                      { label: t("Canonical table"), value: <span title={f.table}>{f.table_text ? mt(`table.${f.message_id.split(".")[1]}.${f.table}`, f.table_text) : humanize(f.table)}</span> },
                      { label: t("Dimension"), value: DIMENSION[f.dimension]?.() ?? f.dimension },
                      { label: t("Source"), value: <span title={f.source}><CitedText text={mt(`${f.message_id}.source`, f.cite)} /></span> },
                    ]}
                    keys={{ label: t("Failing keys"), shown: f.keys.slice(0, KEYS_SHOWN),
                      more: f.keys.length > KEYS_SHOWN ? t("and {n} more", { n: formatInt(f.keys.length - KEYS_SHOWN) }) : undefined }} />
                </li>
              ))}
            </ul>
          </>
        ) : <p className="mx-muted">{t("The pack's consistency checks pass.")}</p>}
      {c?.not_run.length ? <p className="mx-muted">{t("{n, plural, one {# consistency check did not run} other {# consistency checks did not run}}: it needs keys the move or the target has not given yet.", { n: c.not_run.length })}</p> : null}
      {issues?.status === "written" && issues.failing_records ? (
        <p className="mx-muted">
          {t("{n, plural, one {# failing record is} other {# failing records are}} kept as record issues of the source run, in the worklist and the readiness forecast.", { n: issues.failing_records })}{" "}
          <Button variant="ghost" href={withFixture("/mdm/issues", fx)} title={t("Open the record issues")}>{t("Record issues")}</Button>
        </p>
      ) : issues?.status === "skipped" && issues.reason === "no_source_run" ? (
        <p className="mx-muted">{t("The run names no analysis run of its source, so these findings stay on this dry run and are not in the worklist.")}</p>
      ) : issues?.status === "failed" ? (
        <p role="status" className="mx-muted">{t("The findings could not be kept as record issues. Run the dry run again.")}</p>
      ) : null}
    </>
  );
}
