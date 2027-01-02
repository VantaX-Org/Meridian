"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatInt } from "@/lib/format";
import { ruleText, type KeyedText } from "@/lib/v2/rule-text";
import { t } from "@/lib/v2/i18n";
import { roleReason, useCan } from "@/lib/permissions";
import { useFixture } from "@/lib/api/v2/fixture";
import { errorSentence } from "@/lib/api/v2/client";
import type { StagingReconcile } from "@/lib/api/v2/migration";
import {
  cloudDryRun, cloudLoad, cloudReconcile, downloadCloudFiles, downloadCloudTemplate, generateCloudRules, getCloudLoadRecords, readCloudTemplate,
  type CloudCell, type CloudDryRun, type CloudLoadOut, type CloudRecords, type CloudStep, type CloudStoredRecord, type CloudTargetRules, type CloudTemplateRead,
} from "@/lib/api/v2/cloudload";
import { Button, Card, DataTable, EmptyState, Field, FieldChip, FileDrop, Input, StatTile, Stepper, useToast } from "@/ui/kit";
import { Gate, when } from "./common";
import { invalidateLoad } from "./hooks";
import { WorkbookApproval } from "./CockpitLoad";

const ROWS_SHOWN = 100;

type FindingRow = { set: string; key: string; rule: string; severity: string; message: string } & KeyedText;
const findingRows = (d: CloudDryRun): FindingRow[] =>
  Object.entries(d.records).flatMap(([set, recs]) => Object.entries(recs).flatMap(([key, fs]) => fs.map((f) => ({ set, key, ...f }))));

/**
 * The load into an SAP Ariba or SAP Concur target: the target rules from SAP's documented import and API layouts,
 * the collection template and the filled file read back, the dry run (with Ariba's import order and Concur's
 * one-route-per-user check), the import files, the four-eyes approval, the API load, per-record results and the
 * read-back. Every write keeps the server's guards; this screen only calls them.
 */
export function CloudFileLoad({ id, systemId, kind }: { id: string; systemId: string; kind: "ariba" | "concur" }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan();
  const ariba = kind === "ariba";
  const [entity, setEntity] = useState("");
  const [rules, setRules] = useState<CloudTargetRules | null>(null);
  const [read, setRead] = useState<CloudTemplateRead | null>(null);
  const [dry, setDry] = useState<CloudDryRun | null>(null);
  const [out, setOut] = useState<CloudLoadOut | null>(null);
  const [recon, setRecon] = useState<StagingReconcile | null>(null);
  const records: CloudRecords = read?.records ?? {};
  const total = Object.values(records).reduce((n, v) => n + v.length, 0);
  const counts = Object.entries(records).map(([o, v]) => [o, v.length] as const);
  const hasEmployeeFile = Boolean(records.Employee305?.length || records.Travel350?.length);

  const loadedKey = ["load", fx, "cloud-records", id];
  const loaded = useQuery({ queryKey: loadedKey, queryFn: () => getCloudLoadRecords(id) });

  const gen = useMutation({
    mutationFn: () => generateCloudRules(systemId),
    onSuccess: (r) => { setRules(r); toast(t("Target rules generated"), "good"); },
    onError: (e) => toast(errorSentence(e, t("The target rules could not be generated")), "bad"),
  });
  const tpl = useMutation({
    mutationFn: () => downloadCloudTemplate(id, kind),
    onSuccess: () => toast(t("Template downloaded"), "good"),
    onError: (e) => toast(errorSentence(e, t("The template could not be built")), "bad"),
  });
  const back = useMutation({
    mutationFn: (f: File) => readCloudTemplate(id, f),
    onSuccess: (r) => { setRead(r); setDry(null); setOut(null); },
    onError: (e) => { setRead(null); toast(errorSentence(e, t("The filled template could not be read")), "bad"); },
  });
  const check = useMutation({
    mutationFn: () => cloudDryRun(id, records),
    onSuccess: (r) => { setDry(r); void invalidateLoad(qc); },
    onError: (e) => toast(errorSentence(e, t("The dry run failed")), "bad"),
  });
  const files = useMutation({
    mutationFn: () => downloadCloudFiles(id, records, entity.trim() || undefined),
    onSuccess: () => toast(t("Import files downloaded"), "good"),
    onError: (e) => toast(errorSentence(e, t("The import files could not be written")), "bad"),
  });
  const send = useMutation({
    mutationFn: () => cloudLoad(id, records),
    onSuccess: (r) => { setOut(r); toast(r.status === "completed" ? t("Load finished") : t("Nothing was sent"), r.status === "completed" ? "good" : "bad"); void qc.invalidateQueries({ queryKey: loadedKey }); },
    onError: (e) => toast(errorSentence(e, t("The load was refused")), "bad"),
  });
  const rec = useMutation({
    mutationFn: () => cloudReconcile(id, records),
    onSuccess: (r) => { setRecon(r); toast(t("Reconciliation finished"), "info"); void qc.invalidateQueries({ queryKey: loadedKey }); },
    onError: (e) => toast(errorSentence(e, t("The reconciliation failed")), "bad"),
  });

  const steps = [
    { id: "rules", label: t("Target rules"), state: rules ? "done" as const : undefined },
    { id: "template", label: t("Collection template"), state: read ? "done" as const : undefined },
    { id: "dry", label: t("Dry run"), state: dry ? (dry.ok ? "done" as const : "error" as const) : undefined },
    { id: "load", label: t("Files or approved load"), state: out?.status === "completed" ? "done" as const : undefined },
    { id: "recon", label: t("Reconcile"), state: recon ? "done" as const : undefined },
  ];
  const current = recon || out ? 4 : dry ? 3 : read ? 2 : rules ? 1 : 0;
  const findings = dry ? findingRows(dry) : [];
  const stored = loaded.data?.records ?? [];
  const filesTitle = !can("export") ? roleReason("export") : !dry ? t("Run the dry run first.") : !dry.ok ? t("The dry run found errors.")
    : !ariba && !hasEmployeeFile ? t("No 305 or 350 record to write.") : !ariba && !entity.trim() ? t("Give the entity code first.") : undefined;

  return (
    <>
      <Stepper label={ariba ? t("Load into SAP Ariba") : t("Load into SAP Concur")} size="compact" current={current} steps={steps} />

      <Card title={t("Target rules")} sub={ariba
        ? t("From the import files SAP documents for supplier management and the Supplier Data API: required columns, lengths and values")
        : t("From the schemas SAP documents for the User Provisioning Service v4, List Item Bulk v4 and the 305/350 employee import")}>
        <div className="mx-links">
          <Button onClick={() => gen.mutate()} disabled={!can("manage_systems") || gen.isPending}
            title={!can("manage_systems") ? roleReason("manage_systems") : t("Reads SAP's documented layouts only. Nothing is sent.")}>
            {gen.isPending ? t("Working…") : t("Generate the target rules")}
          </Button>
        </div>
        {rules ? <p className="mx-muted">{t("{n, plural, one {# rule} other {# rules}} generated.", { n: Number(rules.summary.rules ?? 0) })}</p> : null}
      </Card>

      <Card title={t("Collection template")} sub={t("One sheet per documented layout, each column with what SAP says of it and dropdowns of its documented values")}>
        <div className="mx-links">
          <Button onClick={() => tpl.mutate()} disabled={!can("export") || tpl.isPending} title={!can("export") ? roleReason("export") : undefined}>
            {tpl.isPending ? t("Working…") : t("Download the template")}
          </Button>
        </div>
        <FileDrop accept=".xlsx" label={t("The filled template")} status={back.isPending ? t("Working…") : read ? t("{n, plural, one {# record} other {# records}} read", { n: total }) : t("Drop the filled template of this run here, or choose a file")}
          onFile={(f) => { if (f && can("export")) back.mutate(f); }} />
        {read ? (
          <>
            <dl className="mx-tiles">
              {counts.map(([o, n]) => <StatTile key={o} label={o} value={formatInt(n)} />)}
              <StatTile label={t("Cells refused")} value={formatInt(read.refused.length)} note={t("Their rows are not taken; fix them in the file")} />
            </dl>
            {read.refused.length ? (
              <DataTable<CloudCell>
                label={t("Cells refused")}
                rows={read.refused.slice(0, ROWS_SHOWN)}
                rowKey={(c) => `${c.sheet}|${c.row}|${c.field}`}
                columns={[
                  { key: "s", label: t("Sheet"), render: (c) => c.sheet },
                  { key: "r", label: t("Row"), align: "end", render: (c) => formatInt(c.row) },
                  { key: "f", label: t("Column"), render: (c) => <FieldChip code={c.field} /> },
                  { key: "w", label: t("Why"), render: (c) => c.reason },
                ]}
              />
            ) : null}
            {Object.entries(read.skipped).map(([sh, why]) => <p key={sh} className="mx-muted">{t("Sheet {sheet} skipped: {why}", { sheet: sh, why })}</p>)}
          </>
        ) : null}
      </Card>

      <Card title={t("Dry run")} sub={ariba
        ? t("Meridian's own check: the target rules, and the order SAP documents for the imports. Nothing is sent.")
        : t("Meridian's own check: the target rules, and that no user is provisioned by both UPS v4 and the employee file, which SAP says must not be mixed. Nothing is sent.")}>
        <div className="mx-links">
          <Button onClick={() => check.mutate()} disabled={!can("export") || !total || check.isPending}
            title={!can("export") ? roleReason("export") : !total ? t("Read a filled template first.") : undefined}>
            {check.isPending ? t("Working…") : t("Run the dry run")}
          </Button>
        </div>
        {dry ? (
          <>
            <dl className="mx-tiles">
              <StatTile label={t("Verdict")} value={dry.ok ? t("Ready") : t("Not ready")} note={t("Ready when no record breaks a blocking rule")} />
              {Object.entries(dry.sets).map(([s, x]) => (
                <StatTile key={s} label={x.label ?? s} value={x.error ? t("Refused") : formatInt(x.records ?? 0)}
                  note={x.error ?? t("{e, plural, one {# blocking finding} other {# blocking findings}}, {n, plural, one {# warning} other {# warnings}}", { e: x.errors ?? 0, n: x.warnings ?? 0 })} />
              ))}
            </dl>
            {dry.route_conflicts.map((c) => <p key={c} role="alert" className="mx-muted">{c}</p>)}
            {dry.warnings.map((w) => <p key={w} className="mx-muted">{w}</p>)}
            {Object.entries(dry.sets).filter(([, x]) => x.unknown_columns?.length).map(([s, x]) => (
              <p key={s} className="mx-muted">{t("{set}: columns SAP does not document for this layout: {cols}", { set: s, cols: (x.unknown_columns ?? []).join(", ") })}</p>
            ))}
            {dry.order.length ? (
              <DataTable<CloudStep>
                label={t("Import order")}
                rows={dry.order}
                rowKey={(s) => s.file}
                columns={[
                  { key: "n", label: t("Step"), align: "end", render: (s) => formatInt(s.step) },
                  { key: "f", label: t("File"), render: (s) => <FieldChip code={s.file} description={s.object} /> },
                  { key: "r", label: t("Records"), align: "end", render: (s) => formatInt(s.rows) },
                  { key: "w", label: t("Why here"), render: (s) => s.why },
                ]}
              />
            ) : null}
            {findings.length ? (
              <DataTable<FindingRow>
                label={t("Findings")}
                rows={findings.slice(0, ROWS_SHOWN)}
                rowKey={(f) => `${f.set}|${f.key}|${f.rule}`}
                columns={[
                  { key: "k", label: t("Record"), render: (f) => <FieldChip code={f.key} description={f.set} /> },
                  { key: "r", label: t("Rule"), render: (f) => <FieldChip code={f.rule} description={ruleText(f)} /> },
                  { key: "s", label: t("Severity"), render: (f) => (f.severity === "high" ? t("Blocking") : t("Warning")) },
                ]}
              />
            ) : <EmptyState heading={t("No finding")} body={t("Every record passes the target rules.")} />}
          </>
        ) : <EmptyState heading={t("Not checked yet")} body={t("Read a filled template, then run the dry run. A second user approves the records it checked.")} />}
      </Card>

      <Card title={t("Import files")} sub={ariba
        ? t("The CSV files numbered in SAP's import order, for the site's data import. Suppliers and contacts load this way only.")
        : t("The 305/350 employee import file for your file transfer. Its users are then held for the file route: UPS v4 will refuse them.")}>
        <div className="mx-links">
          {!ariba ? <Field label={t("Entity code")} hint={t("The file is named after it")}><Input value={entity} onChange={(e) => setEntity(e.target.value)} /></Field> : null}
          <Button onClick={() => files.mutate()} disabled={Boolean(filesTitle) || files.isPending} title={filesTitle}>
            {files.isPending ? t("Working…") : t("Download the import files")}
          </Button>
        </div>
      </Card>

      <Card title={t("Records approval")} sub={t("A second user approves the exact records checked last; changed records need a new dry run and approval")}>
        <WorkbookApproval id={id} records />
      </Card>

      <Card title={t("Load")} sub={ariba
        ? t("Sends the qualification and preferred supplier records through the Supplier Data API. The server refuses it unless live write-back is on, the target is a flagged migration target and the records are the approved ones.")
        : t("Sends the users through the User Provisioning Service v4 and the list items through List Item Bulk v4. The server refuses it unless live write-back is on, the target is a flagged migration target and the records are the approved ones.")}>
        <div className="mx-links">
          <Button variant="primary" onClick={() => send.mutate()} disabled={!can("apply") || !dry?.ok || send.isPending}
            title={!can("apply") ? roleReason("apply") : !dry ? t("Run the dry run first.") : !dry.ok ? t("The dry run found errors.") : undefined}>
            {send.isPending ? t("Working…") : t("Load the approved records")}
          </Button>
        </div>
        {send.isError ? <p role="alert" className="mx-muted">{errorSentence(send.error, t("The load was refused"))}</p> : null}
        {out?.status === "refused" ? <p role="status" className="mx-muted">{out.reason}</p> : null}
        {out?.status === "skipped" ? <p role="status" className="mx-muted">{t("Nothing was sent: this tenant is a sandbox.")}</p> : null}
      </Card>

      <Card title={t("Results")} sub={t("Each record as the target answered it")}>
        <Gate loading={loaded.isLoading} error={loaded.isError} retry={() => void loaded.refetch()} what={t("the load results")}>
          {stored.length ? (
            <>
              <dl className="mx-tiles">
                {Object.entries(loaded.data?.counts ?? {}).map(([st, n]) => <StatTile key={st} label={statusText(st)} value={formatInt(n)} />)}
              </dl>
              <DataTable<CloudStoredRecord>
                label={t("Records sent")}
                rows={stored}
                rowKey={(r) => `${r.object}|${r.record_key}`}
                columns={[
                  { key: "k", label: t("Record"), render: (r) => <FieldChip code={r.record_key} description={r.object} /> },
                  { key: "o", label: t("Operation"), render: (r) => (r.operation === "update" ? t("Update") : r.operation === "create" ? t("Create") : r.operation ?? "") },
                  { key: "s", label: t("Status"), sort: (r) => r.status, render: (r) => statusText(r.status) },
                  { key: "c", label: t("HTTP"), align: "end", render: (r) => (r.http_code ?? "") },
                  { key: "m", label: t("Message"), render: (r) => r.message ?? "" },
                ]}
              />
            </>
          ) : <EmptyState heading={t("Nothing loaded yet")} body={t("After the load, each record shows here with the target's answer.")} />}
        </Gate>
      </Card>

      <Card title={t("Reconcile")} sub={t("Reads each loaded record back from the target and compares it with what was sent; a provisioning request still running is asked again. Reads only.")}>
        <div className="mx-links">
          <Button onClick={() => rec.mutate()} disabled={!can("apply") || !total || !stored.length || rec.isPending}
            title={!can("apply") ? roleReason("apply") : !stored.length ? t("Load the records first.") : !total ? t("Read the filled template that was loaded.") : undefined}>
            {rec.isPending ? t("Working…") : t("Reconcile the load")}
          </Button>
        </div>
        {recon ? (
          <>
            <dl className="mx-tiles">
              <StatTile label={t("Records sent")} value={formatInt(recon.summary.records)} />
              <StatTile label={t("Found in the target")} value={formatInt(recon.summary.found)} note={`${t("Missing")}: ${formatInt(recon.summary.missing)}`} />
              <StatTile label={t("Records that differ")} value={formatInt(recon.summary.records_with_diffs)} note={t("Reconciled {d}", { d: when(recon.at) })} />
            </dl>
            {recon.records.some((x) => x.found === false || x.diff_fields.length) ? (
              <DataTable<StagingReconcile["records"][number]>
                label={t("Records missing or different")}
                rows={recon.records.filter((x) => x.found === false || x.diff_fields.length).slice(0, ROWS_SHOWN)}
                rowKey={(x) => `${x.module}|${x.record_key}`}
                columns={[
                  { key: "k", label: t("Record"), render: (x) => <FieldChip code={x.record_key} description={x.module} /> },
                  { key: "f", label: t("Found"), render: (x) => (x.found ? t("Yes") : t("No")) },
                  { key: "d", label: t("Fields that differ"), render: (x) => x.diff_fields.join(", ") },
                ]}
              />
            ) : <EmptyState heading={t("Every record is in the target as sent")} body={t("No record is missing and no field differs.")} />}
          </>
        ) : <EmptyState heading={t("Not reconciled yet")} body={t("After the load, reconcile it to see what the target holds.")} />}
      </Card>
    </>
  );
}

function statusText(s: string): string {
  return s === "created" ? t("Created") : s === "updated" ? t("Updated") : s === "accepted" ? t("Accepted")
    : s === "pending" ? t("Still provisioning") : s === "failed" ? t("Failed")
    : s === "in_doubt" ? t("Outcome unknown: read it back before resending") : s;
}
