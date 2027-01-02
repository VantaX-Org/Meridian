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
  downloadFgFile, fgDryRun, fgReconcile, fgUpload, generateFgRules, getFgConnectors, getFgUploads, putFgConnector, readFgFile,
  type FgConnector, type FgDryRun, type FgFileRead, type FgRules, type FgUpload, type FgUploadOut, type FgVersion,
} from "@/lib/api/v2/fieldglass";
import { Button, Card, DataTable, EmptyState, Field, FieldChip, FileDrop, Input, Select, StatTile, Stepper, useToast } from "@/ui/kit";
import { Gate, when } from "./common";
import { invalidateLoad } from "./hooks";
import { WorkbookApproval } from "./CockpitLoad";

const ROWS_SHOWN = 100;
const VERSIONS: FgVersion[] = ["API-V1.0", "API-A-V1.0", "BULK-DELTA-V1.0", "BULK-FULL-V1.0"];

type FindingRow = { set: string; key: string; rule: string; severity: string; message: string } & KeyedText;
const findingRows = (d: FgDryRun): FindingRow[] =>
  Object.entries(d.records).flatMap(([set, recs]) => Object.entries(recs).flatMap(([key, fs]) => fs.map((f) => ({ set, key, ...f }))));

/**
 * The load into an SAP Fieldglass target through its upload connectors: each connector's name, version and downloaded
 * template, the target rules from the documented layouts, the upload file per connector, the filled file read back,
 * the dry run, the four-eyes approval of those exact records, the upload and the read-back through the download
 * connectors. Every write keeps the server's guards; this screen only calls them.
 */
export function FieldglassLoad({ id, systemId }: { id: string; systemId: string }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan();
  const [object, setObject] = useState("");
  const [connector, setConnector] = useState("");
  const [download, setDownload] = useState("");
  const [version, setVersion] = useState<FgVersion | "">("");
  const [template, setTemplate] = useState<File | null>(null);
  const [rules, setRules] = useState<FgRules | null>(null);
  const [read, setRead] = useState<FgFileRead | null>(null);
  const [dry, setDry] = useState<FgDryRun | null>(null);
  const [out, setOut] = useState<FgUploadOut | null>(null);
  const [recon, setRecon] = useState<StagingReconcile | null>(null);
  const records = read?.records ?? {};
  const total = Object.values(records).reduce((n, v) => n + v.length, 0);

  const catKey = ["load", fx, "fg-connectors", systemId];
  const cat = useQuery({ queryKey: catKey, queryFn: () => getFgConnectors(systemId) });
  const upKey = ["load", fx, "fg-uploads", id];
  const sent = useQuery({ queryKey: upKey, queryFn: () => getFgUploads(id) });

  const put = useMutation({
    mutationFn: async () => putFgConnector(systemId, object, { connector_name: connector.trim() || undefined, download_name: download.trim() || undefined, version: version || undefined, template: template ? await template.text() : undefined }),
    onSuccess: () => { toast(t("Connector saved"), "good"); setConnector(""); setDownload(""); setVersion(""); setTemplate(null); void qc.invalidateQueries({ queryKey: catKey }); },
    onError: (e) => toast(errorSentence(e, t("The connector could not be saved")), "bad"),
  });
  const gen = useMutation({
    mutationFn: () => generateFgRules(systemId),
    onSuccess: (r) => { setRules(r); toast(t("Target rules generated"), "good"); },
    onError: (e) => toast(errorSentence(e, t("The target rules could not be generated")), "bad"),
  });
  const file = useMutation({
    mutationFn: (o: string) => downloadFgFile(id, o),
    onSuccess: () => toast(t("Template downloaded"), "good"),
    onError: (e) => toast(errorSentence(e, t("The template could not be built")), "bad"),
  });
  const back = useMutation({
    mutationFn: (f: File) => readFgFile(id, f),
    onSuccess: (r) => { setRead(r); setDry(null); setOut(null); },
    onError: (e) => { setRead(null); toast(errorSentence(e, t("The filled file could not be read")), "bad"); },
  });
  const check = useMutation({
    mutationFn: () => fgDryRun(id, records),
    onSuccess: (r) => { setDry(r); void invalidateLoad(qc); },
    onError: (e) => toast(errorSentence(e, t("The dry run failed")), "bad"),
  });
  const send = useMutation({
    mutationFn: () => fgUpload(id, records),
    onSuccess: (r) => { setOut(r); toast(r.status === "completed" ? t("Upload received by Fieldglass") : t("Not every file was received"), r.status === "completed" ? "good" : "bad"); void qc.invalidateQueries({ queryKey: upKey }); },
    onError: (e) => toast(errorSentence(e, t("The upload was refused")), "bad"),
  });
  const rec = useMutation({
    mutationFn: () => fgReconcile(id, records),
    onSuccess: (r) => { setRecon(r); toast(t("Reconciliation finished"), "info"); },
    onError: (e) => toast(errorSentence(e, t("The reconciliation failed")), "bad"),
  });

  const list = cat.data?.connectors ?? [];
  const ready = list.filter((c) => !c.refusal);
  const uploads = sent.data?.uploads ?? [];
  const steps = [
    { id: "conn", label: t("Connectors"), state: ready.length ? "done" as const : undefined },
    { id: "rules", label: t("Target rules"), state: rules ? "done" as const : undefined },
    { id: "file", label: t("Upload file"), state: read ? "done" as const : undefined },
    { id: "dry", label: t("Dry run"), state: dry ? (dry.ok ? "done" as const : "error" as const) : undefined },
    { id: "up", label: t("Approve and upload"), state: out?.status === "completed" ? "done" as const : undefined },
    { id: "recon", label: t("Reconcile"), state: recon ? "done" as const : undefined },
  ];
  const current = recon || out ? 5 : dry ? 4 : read ? 3 : rules ? 2 : ready.length ? 1 : 0;
  const findings = dry ? findingRows(dry) : [];

  return (
    <>
      <Stepper label={t("Load into SAP Fieldglass")} size="compact" current={current} steps={steps} />

      <Card title={t("Connectors")} sub={t("The upload connectors Meridian loads, in the layout the SAP Fieldglass Connector Library documents, with this tenant's names, versions and templates")}>
        <Gate loading={cat.isLoading} error={cat.isError} retry={() => void cat.refetch()} what={t("the connectors")}>
          <DataTable<FgConnector>
            label={t("Connectors")}
            rows={list}
            rowKey={(c) => c.object}
            columns={[
              { key: "n", label: t("Connector"), render: (c) => <FieldChip code={c.name} description={c.connector ?? t("No connector name yet")} /> },
              { key: "v", label: t("Version"), render: (c) => c.version ?? t("Not set") },
              { key: "tp", label: t("Template"), render: (c) => (c.template ? t("Tenant template") : t("Documented layout")) },
              { key: "m", label: t("Missing columns"), render: (c) => c.missing.join(", ") },
              { key: "r", label: t("Upload"), render: (c) => c.refusal ?? t("Ready") },
              { key: "f", label: t("File"), render: (c) => (
                <Button onClick={() => file.mutate(c.object)} disabled={!can("export") || file.isPending} title={!can("export") ? roleReason("export") : undefined}>
                  {t("Download the template")}
                </Button>
              ) },
            ]}
          />
        </Gate>
        <div className="mx-links">
          <Field label={t("Connector")}>
            <Select value={object} onChange={(e) => setObject(e.target.value)}
              options={[{ value: "", label: t("Choose a connector") }, ...list.map((c) => ({ value: c.object, label: c.name }))]} />
          </Field>
          <Field label={t("Upload connector name")} hint={t("As the tenant names it on its Connectors page")}><Input value={connector} onChange={(e) => setConnector(e.target.value)} /></Field>
          <Field label={t("Download connector name")} hint={t("Used only to read the records back")}><Input value={download} onChange={(e) => setDownload(e.target.value)} /></Field>
          <Field label={t("Version")}>
            <Select value={version} onChange={(e) => setVersion(e.target.value as FgVersion | "")}
              options={[{ value: "", label: t("Keep the stored version") }, ...VERSIONS.map((v) => ({ value: v, label: v }))]} />
          </Field>
        </div>
        <FileDrop accept=".csv,.txt" label={t("The template from the Upload Data page (optional)")} status={template ? template.name : t("Drop the template the tenant downloads, so its own column labels and custom fields are used")} onFile={setTemplate} />
        <div className="mx-links">
          <Button onClick={() => put.mutate()} disabled={!can("manage_systems") || !object || put.isPending}
            title={!can("manage_systems") ? roleReason("manage_systems") : !object ? t("Choose a connector first.") : undefined}>
            {put.isPending ? t("Working…") : t("Save the connector")}
          </Button>
          <Button onClick={() => gen.mutate()} disabled={!can("manage_systems") || gen.isPending}
            title={!can("manage_systems") ? roleReason("manage_systems") : t("Reads the stored layouts only. Nothing is written.")}>
            {gen.isPending ? t("Working…") : t("Generate the target rules")}
          </Button>
        </div>
        {rules ? <p className="mx-muted">{t("{n, plural, one {# rule} other {# rules}} generated.", { n: rules.rules })}</p> : null}
        {(cat.data?.gaps ?? []).length ? (
          <ul className="mx-muted">{(cat.data?.gaps ?? []).map((g) => <li key={g}>{g}</li>)}</ul>
        ) : null}
      </Card>

      <Card title={t("Upload file")} sub={t("The filled upload file of one connector; its Type header names the connector")}>
        <FileDrop accept=".csv,.txt" label={t("The filled upload file")} status={back.isPending ? t("Working…") : read ? t("{n, plural, one {# record} other {# records}} read", { n: total }) : t("Drop the filled file of this run here, or choose a file")}
          onFile={(f) => { if (f && can("export")) back.mutate(f); }} />
        {read?.unknown_columns.length ? <p className="mx-muted">{t("Columns the connector does not have: {cols}", { cols: read.unknown_columns.join(", ") })}</p> : null}
      </Card>

      <Card title={t("Dry run")} sub={t("SAP Fieldglass documents no test-run mode for uploads. This dry run is Meridian's own: the target rules on the records, per modification type. Nothing is sent.")}>
        <div className="mx-links">
          <Button onClick={() => check.mutate()} disabled={!can("export") || !total || check.isPending}
            title={!can("export") ? roleReason("export") : !total ? t("Read a filled file first.") : undefined}>
            {check.isPending ? t("Working…") : t("Run the dry run")}
          </Button>
        </div>
        {dry ? (
          <>
            <dl className="mx-tiles">
              <StatTile label={t("Verdict")} value={dry.ok ? t("Ready") : t("Not ready")} note={dry.stale ?? t("Ready when no record breaks a blocking rule")} />
              {Object.entries(dry.sets).map(([s, x]) => (
                <StatTile key={s} label={s} value={x.error ? t("Refused") : formatInt(x.records)}
                  note={x.error ?? t("{e, plural, one {# blocking finding} other {# blocking findings}}, {n, plural, one {# warning} other {# warnings}}", { e: x.errors ?? 0, n: x.warnings ?? 0 })} />
              ))}
            </dl>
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
            ) : <EmptyState heading={t("No finding")} body={t("Every record passes the target rules that could run.")} />}
          </>
        ) : <EmptyState heading={t("Not checked yet")} body={t("Read a filled file, then run the dry run. A second user approves the records it checked.")} />}
      </Card>

      <Card title={t("Records approval")} sub={t("A second user approves the exact records checked last; changed records need a new dry run and approval")}>
        <WorkbookApproval id={id} records />
      </Card>

      <Card title={t("Upload")} sub={t("Sends one file per connector, in load order. The server refuses it unless live write-back is on, the target is a flagged migration target, no connector is BULK-FULL and the records are the approved ones.")}>
        <div className="mx-links">
          <Button variant="primary" onClick={() => send.mutate()} disabled={!can("apply") || !dry?.ok || send.isPending}
            title={!can("apply") ? roleReason("apply") : !dry ? t("Run the dry run first.") : !dry.ok ? t("The dry run found errors.") : undefined}>
            {send.isPending ? t("Working…") : t("Upload the approved records")}
          </Button>
        </div>
        {send.isError ? <p role="alert" className="mx-muted">{errorSentence(send.error, t("The upload was refused"))}</p> : null}
        {out?.status === "refused" ? <p role="status" className="mx-muted">{out.reason}</p> : null}
        {out?.status === "skipped" ? <p role="status" className="mx-muted">{t("Nothing was sent: this tenant is a sandbox.")}</p> : null}
        <Gate loading={sent.isLoading} error={sent.isError} retry={() => void sent.refetch()} what={t("the uploads")}>
          {uploads.length ? (
            <DataTable<FgUpload>
              label={t("Files sent")}
              rows={uploads}
              rowKey={(u) => `${u.object}|${u.file_sha256 ?? ""}`}
              columns={[
                { key: "o", label: t("Connector"), render: (u) => <FieldChip code={u.object} /> },
                { key: "n", label: t("Records"), align: "end", render: (u) => formatInt(u.records) },
                { key: "s", label: t("Status"), render: (u) => statusText(u.status) },
                { key: "c", label: t("HTTP"), align: "end", render: (u) => (u.http_code ?? "") },
                { key: "m", label: t("Message"), render: (u) => u.message ?? "" },
                { key: "a", label: t("Sent"), render: (u) => when(u.uploaded_at ?? null) },
              ]}
            />
          ) : <EmptyState heading={t("Nothing uploaded yet")} body={t("Fieldglass confirms only that a file arrived; its Integration Audit Trail holds each record's result. Reconcile to see what it holds.")} />}
        </Gate>
      </Card>

      <Card title={t("Reconcile")} sub={t("Reads each object back through its download connector and compares it with what was sent. Reads only.")}>
        <div className="mx-links">
          <Button onClick={() => rec.mutate()} disabled={!can("apply") || !total || !uploads.length || rec.isPending}
            title={!can("apply") ? roleReason("apply") : !uploads.length ? t("Upload the records first.") : !total ? t("Read the filled file that was uploaded.") : undefined}>
            {rec.isPending ? t("Working…") : t("Reconcile the load")}
          </Button>
        </div>
        {recon ? (
          <dl className="mx-tiles">
            <StatTile label={t("Records sent")} value={formatInt(recon.summary.records)} />
            <StatTile label={t("Found in the target")} value={formatInt(recon.summary.found)} note={`${t("Missing")}: ${formatInt(recon.summary.missing)}`} />
            <StatTile label={t("Records that differ")} value={formatInt(recon.summary.records_with_diffs)} note={t("Reconciled {d}", { d: when(recon.at) })} />
          </dl>
        ) : <EmptyState heading={t("Not reconciled yet")} body={t("After the load, reconcile it to see what the target holds.")} />}
      </Card>
    </>
  );
}

function statusText(s: string): string {
  return s === "received" ? t("Received") : s === "failed" ? t("Failed") : s === "in_doubt" ? t("Outcome unknown: read it back before resending") : s;
}
