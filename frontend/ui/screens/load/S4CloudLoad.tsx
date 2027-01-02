"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatInt } from "@/lib/format";
import { ruleText, type KeyedText } from "@/lib/v2/rule-text";
import { t } from "@/lib/v2/i18n";
import { roleReason, useCan } from "@/lib/permissions";
import { useFixture } from "@/lib/api/v2/fixture";
import { errorSentence } from "@/lib/api/v2/client";
import { getMappingPacks, type StagingReconcile } from "@/lib/api/v2/migration";
import {
  downloadS4Template, generateS4Rules, getS4LoadRecords, getServiceDocuments, putServiceDocument, readS4Template, readValueLists,
  refreshServiceDocuments, s4DryRun, s4Load, s4Reconcile, type S4Cell, type S4DryRun, type S4LoadOut, type S4Records, type S4StoredRecord,
  type S4TargetRules, type S4TemplateRead, type ServiceDocument,
} from "@/lib/api/v2/s4load";
import { Button, Card, DataTable, EmptyState, Field, FieldChip, FileDrop, Input, Select, StatTile, Stepper, useToast } from "@/ui/kit";
import { Gate, when } from "./common";
import { invalidateLoad } from "./hooks";
import { WorkbookApproval } from "./CockpitLoad";

const GAPS_SHOWN = 5;
const ROWS_SHOWN = 100;

/** The findings of a dry run, one row per record and rule. */
type FindingRow = { set: string; key: string; rule: string; severity: string; message: string } & KeyedText;
const findingRows = (d: S4DryRun): FindingRow[] =>
  Object.entries(d.records).flatMap(([set, recs]) => Object.entries(recs).flatMap(([key, fs]) => fs.map((f) => ({ set, key, ...f }))));

/**
 * The whole load into an S/4HANA Cloud or SAP BTP target through its OData APIs: the services' $metadata, the value
 * lists read from the target, the target rules, the collection template and the filled file read back, the dry run,
 * the four-eyes approval of those exact records, the load, the per-record results and the read-back. Every write
 * keeps the server's guards; this screen only calls them.
 */
export function S4CloudLoad({ id, systemId, btp = false }: { id: string; systemId: string; btp?: boolean }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan();
  const [service, setService] = useState("");
  const [scenario, setScenario] = useState("");
  const [path, setPath] = useState("");
  const [doc, setDoc] = useState<File | null>(null);
  const [pack, setPack] = useState("");
  const [rules, setRules] = useState<S4TargetRules | null>(null);
  const [read, setRead] = useState<S4TemplateRead | null>(null);
  const [dry, setDry] = useState<S4DryRun | null>(null);
  const [out, setOut] = useState<S4LoadOut | null>(null);
  const [recon, setRecon] = useState<StagingReconcile | null>(null);
  const records: S4Records = read?.records ?? {};
  const total = Object.values(records).reduce((n, v) => n + v.length, 0);

  const docsKey = ["load", fx, "s4-docs", systemId];
  const docs = useQuery({ queryKey: docsKey, queryFn: () => getServiceDocuments(systemId) });
  const packs = useQuery({ queryKey: ["ui", "load", fx, "mapping-packs"], queryFn: getMappingPacks, staleTime: 60000 });
  const loaded = useQuery({ queryKey: ["load", fx, "s4-records", id], queryFn: () => getS4LoadRecords(id) });
  const refetchDocs = () => void qc.invalidateQueries({ queryKey: docsKey });

  const put = useMutation({
    mutationFn: async () => putServiceDocument(systemId, service.trim(), { scenario: scenario.trim() || undefined, service_path: path.trim() || undefined, edmx: doc ? await doc.text() : undefined }),
    onSuccess: () => { toast(t("Service document saved"), "good"); setService(""); setScenario(""); setPath(""); setDoc(null); refetchDocs(); },
    onError: (e) => toast(errorSentence(e, t("The service document could not be saved")), "bad"),
  });
  const refresh = useMutation({
    mutationFn: () => refreshServiceDocuments(systemId),
    onSuccess: () => { toast(t("Reading every service's $metadata from the target"), "info"); refetchDocs(); },
    onError: (e) => toast(errorSentence(e, t("The refresh could not start")), "bad"),
  });
  const values = useMutation({
    mutationFn: () => readValueLists(systemId),
    onSuccess: () => { toast(t("Reading the value lists from the target"), "info"); refetchDocs(); },
    onError: (e) => toast(errorSentence(e, t("The value lists could not be read")), "bad"),
  });
  const gen = useMutation({
    mutationFn: () => generateS4Rules(systemId),
    onSuccess: (r) => { setRules(r); toast(t("Target rules generated"), "good"); },
    onError: (e) => toast(errorSentence(e, t("The target rules could not be generated")), "bad"),
  });
  const tpl = useMutation({
    mutationFn: () => downloadS4Template(id, pack || undefined),
    onSuccess: () => toast(t("Template downloaded"), "good"),
    onError: (e) => toast(errorSentence(e, t("The template could not be built")), "bad"),
  });
  const back = useMutation({
    mutationFn: (f: File) => readS4Template(id, f),
    onSuccess: (r) => { setRead(r); setDry(null); setOut(null); },
    onError: (e) => { setRead(null); toast(errorSentence(e, t("The filled template could not be read")), "bad"); },
  });
  const check = useMutation({
    mutationFn: () => s4DryRun(id, records),
    onSuccess: (r) => { setDry(r); void invalidateLoad(qc); },
    onError: (e) => toast(errorSentence(e, t("The dry run failed")), "bad"),
  });
  const send = useMutation({
    mutationFn: () => s4Load(id, records),
    onSuccess: (r) => { setOut(r); toast(r.status === "completed" ? t("Load finished") : t("Nothing was sent"), r.status === "completed" ? "good" : "bad"); void qc.invalidateQueries({ queryKey: ["load", fx, "s4-records", id] }); },
    onError: (e) => toast(errorSentence(e, t("The load was refused")), "bad"),
  });
  const rec = useMutation({
    mutationFn: () => s4Reconcile(id, records),
    onSuccess: (r) => { setRecon(r); toast(t("Reconciliation finished"), "info"); },
    onError: (e) => toast(errorSentence(e, t("The reconciliation failed")), "bad"),
  });

  const list = docs.data ?? [];
  const withDoc = list.filter((d) => d.metadata_hash);
  const valuesRead = withDoc.length > 0 && withDoc.every((d) => d.value_lists_read !== null);
  const steps = [
    { id: "docs", label: t("Service documents"), state: withDoc.length ? "done" as const : undefined },
    { id: "values", label: t("Value lists"), optional: true, state: valuesRead ? "done" as const : undefined },
    { id: "rules", label: t("Target rules"), state: rules ? "done" as const : undefined },
    { id: "template", label: t("Collection template"), state: read ? "done" as const : undefined },
    { id: "dry", label: t("Dry run"), state: dry ? (dry.ok ? "done" as const : "error" as const) : undefined },
    { id: "load", label: t("Approve and load"), state: out?.status === "completed" ? "done" as const : undefined },
    { id: "recon", label: t("Reconcile"), state: recon ? "done" as const : undefined },
  ];
  const current = recon ? 6 : out ? 6 : dry ? 5 : read ? 4 : rules ? 3 : withDoc.length ? 1 : 0;
  const gaps = rules?.gaps ?? [];
  const findings = dry ? findingRows(dry) : [];
  const stored = loaded.data?.records ?? [];

  return (
    <>
      <Stepper label={btp ? t("Load into SAP BTP") : t("Load into S/4HANA Cloud")} size="compact" current={current} steps={steps} />

      <Card title={t("Service documents")} sub={t("The $metadata of each released OData service the load uses, one per communication scenario")}>
        <Gate loading={docs.isLoading} error={docs.isError} retry={() => void docs.refetch()} what={t("the service documents")}>
          {list.length ? (
            <DataTable<ServiceDocument>
              label={t("Service documents")}
              rows={list}
              rowKey={(d) => d.service}
              columns={[
                { key: "s", label: t("Service"), sort: (d) => d.service, render: (d) => <FieldChip code={d.service} description={d.scenario ?? t("No scenario")} /> },
                { key: "v", label: t("OData version"), render: (d) => d.version ?? t("No document yet") },
                { key: "n", label: t("Entity sets"), align: "end", sort: (d) => d.sets, render: (d) => formatInt(d.sets) },
                { key: "l", label: t("Loadable sets"), align: "end", sort: (d) => d.loadable_sets, render: (d) => formatInt(d.loadable_sets) },
                { key: "vl", label: t("Value lists read"), align: "end", render: (d) => (d.value_lists_read === null ? t("Not read") : formatInt(d.value_lists_read)) },
                { key: "e", label: t("Not read"), render: (d) => Object.keys(d.value_list_errors).map((r) => <FieldChip key={r} code={r} description={d.value_list_errors[r]} />) },
                { key: "f", label: t("Read"), render: (d) => when(d.fetched_at) },
              ]}
            />
          ) : <EmptyState heading={t("No service document yet")} body={t("Add each released OData service the load uses: its name, communication scenario and path, with its $metadata file or a refresh from the target.")} />}
        </Gate>
        <div className="mx-links">
          <Field label={t("Service")}><Input value={service} onChange={(e) => setService(e.target.value)} placeholder="API_BUSINESS_PARTNER" /></Field>
          <Field label={t("Communication scenario")}><Input value={scenario} onChange={(e) => setScenario(e.target.value)} placeholder="SAP_COM_0008" /></Field>
          <Field label={t("Service path")} hint={t("Relative to the system's address, starting /sap/opu/odata")}><Input value={path} onChange={(e) => setPath(e.target.value)} /></Field>
        </div>
        <FileDrop accept=".xml,.edmx" label={t("The service's $metadata (optional)")} status={doc ? doc.name : t("Drop the $metadata document, or leave it out and refresh from the target")} onFile={setDoc} />
        <div className="mx-links">
          <Button onClick={() => put.mutate()} disabled={!can("manage_systems") || !service.trim() || (!doc && !path.trim()) || put.isPending}
            title={!can("manage_systems") ? roleReason("manage_systems") : !service.trim() ? t("Name the service first.") : (!doc && !path.trim()) ? t("Give its $metadata or its path.") : undefined}>
            {put.isPending ? t("Working…") : t("Save the service")}
          </Button>
          <Button onClick={() => refresh.mutate()} disabled={!can("manage_systems") || !list.length || refresh.isPending}
            title={!can("manage_systems") ? roleReason("manage_systems") : t("Reads each service's $metadata from the target. Nothing is written.")}>
            {refresh.isPending ? t("Working…") : t("Refresh from the target")}
          </Button>
          <Button onClick={() => values.mutate()} disabled={!can("manage_systems") || !withDoc.length || values.isPending}
            title={!can("manage_systems") ? roleReason("manage_systems") : t("Reads the value lists the target rules need. Nothing is written.")}>
            {values.isPending ? t("Working…") : t("Read the value lists")}
          </Button>
          <Button onClick={() => refetchDocs()}>{t("Reload")}</Button>
        </div>
      </Card>

      <Card title={t("Target rules")} sub={t("Generated from the services' own $metadata; they judge every record before the load")}>
        <div className="mx-links">
          <Button onClick={() => gen.mutate()} disabled={!can("manage_systems") || !withDoc.length || gen.isPending}
            title={!can("manage_systems") ? roleReason("manage_systems") : !withDoc.length ? t("Add a service document first.") : t("Reads the stored documents only. Nothing is written.")}>
            {gen.isPending ? t("Working…") : t("Generate the target rules")}
          </Button>
        </div>
        {rules ? (
          <>
            <p className="mx-muted">{t("{n, plural, one {# rule} other {# rules}} generated.", { n: Number(rules.summary.rules ?? 0) })}</p>
            {gaps.length ? (
              <ul className="mx-muted">
                {gaps.slice(0, GAPS_SHOWN).map((g) => <li key={g}>{g}</li>)}
                {gaps.length > GAPS_SHOWN ? <li>{t("{n} more gaps", { n: gaps.length - GAPS_SHOWN })}</li> : null}
              </ul>
            ) : null}
          </>
        ) : null}
      </Card>

      <Card title={t("Collection template")} sub={t("One sheet per set the target loads, with help and dropdowns from the target; the run's records written in through a mapping pack")}>
        <div className="mx-links">
          <Field label={t("Prefill through")}>
            <Select value={pack} onChange={(e) => setPack(e.target.value)} disabled={packs.isError}
              options={[{ value: "", label: t("No prefill") }, ...(packs.data?.packs ?? []).map((p) => ({ value: p.pack, label: p.title || p.pack }))]} />
          </Field>
          <Button onClick={() => tpl.mutate()} disabled={!can("export") || !withDoc.length || tpl.isPending}
            title={!can("export") ? roleReason("export") : t("Required cells left blank are marked to fill.")}>
            {tpl.isPending ? t("Working…") : t("Download the template")}
          </Button>
        </div>
        {packs.isError ? <p className="mx-muted">{t("The mapping packs could not be loaded, so the template comes without prefill.")}</p> : null}
        <FileDrop accept=".xlsx" label={t("The filled template")} status={back.isPending ? t("Working…") : read ? t("{n, plural, one {# record} other {# records}} read", { n: total }) : t("Drop the filled template of this run here, or choose a file")}
          onFile={(f) => { if (f && can("export")) back.mutate(f); }} />
        {read ? (
          <>
            <dl className="mx-tiles">
              {Object.entries(read.sets).map(([s, x]) => <StatTile key={s} label={s} value={formatInt(x.rows)} note={t("Records from sheet {sheet}", { sheet: x.sheet })} />)}
              <StatTile label={t("Cells refused")} value={formatInt(read.refused.length)} note={t("Not taken; fix them in the file")} />
            </dl>
            {read.refused.length ? (
              <DataTable<S4Cell>
                label={t("Cells refused")}
                rows={read.refused.slice(0, ROWS_SHOWN)}
                rowKey={(c) => `${c.sheet}|${c.row}|${c.field}`}
                columns={[
                  { key: "s", label: t("Sheet"), render: (c) => c.sheet },
                  { key: "r", label: t("Row"), align: "end", render: (c) => formatInt(c.row) },
                  { key: "f", label: t("Property"), render: (c) => <FieldChip code={c.field} /> },
                  { key: "w", label: t("Why"), render: (c) => c.reason },
                ]}
              />
            ) : null}
            {Object.entries(read.skipped).map(([sh, why]) => <p key={sh} className="mx-muted">{t("Sheet {sheet} skipped: {why}", { sheet: sh, why })}</p>)}
          </>
        ) : null}
      </Card>

      <Card title={t("Dry run")} sub={btp ? t("SAP documents no test-run mode for these OData APIs. This dry run is Meridian's own: the target rules and value lists on the records. Nothing is sent.") : t("SAP documents no test-run mode for the released OData APIs of S/4HANA Cloud. This dry run is Meridian's own: the target rules and value lists on the records. Nothing is sent.")}>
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
                <StatTile key={s} label={s} value={x.error ? t("Refused") : formatInt(x.records)}
                  note={x.error ?? t("{e, plural, one {# blocking finding} other {# blocking findings}}, {n, plural, one {# warning} other {# warnings}}", { e: x.errors ?? 0, n: x.warnings ?? 0 })} />
              ))}
            </dl>
            {Object.entries(dry.sets).filter(([, x]) => x.unknown_properties?.length).map(([s, x]) => (
              <p key={s} className="mx-muted">{t("{set}: properties the target does not have: {props}", { set: s, props: (x.unknown_properties ?? []).join(", ") })}</p>
            ))}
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
            {findings.length > ROWS_SHOWN ? <p className="mx-muted">{t("The first {n} findings are shown.", { n: formatInt(ROWS_SHOWN) })}</p> : null}
          </>
        ) : <EmptyState heading={t("Not checked yet")} body={t("Read a filled template, then run the dry run. A second user approves the records it checked.")} />}
      </Card>

      <Card title={t("Records approval")} sub={t("A second user approves the exact records checked last; changed records need a new dry run and approval")}>
        <WorkbookApproval id={id} records />
      </Card>

      <Card title={t("Load")} sub={t("Sends the approved records through the released OData APIs, one record per change set. The server refuses it unless live write-back is on, the target is a flagged migration target and the records are the approved ones.")}>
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
              <DataTable<S4StoredRecord>
                label={t("Records sent")}
                rows={stored}
                rowKey={(r) => `${r.entity_set}|${r.record_key}`}
                columns={[
                  { key: "k", label: t("Record"), render: (r) => <FieldChip code={r.record_key} description={r.entity_set} /> },
                  { key: "o", label: t("Operation"), render: (r) => (r.operation === "update" ? t("Update") : r.operation === "create" ? t("Create") : "") },
                  { key: "s", label: t("Status"), sort: (r) => r.status, render: (r) => statusText(r.status) },
                  { key: "c", label: t("HTTP"), align: "end", render: (r) => (r.http_code ?? "") },
                  { key: "m", label: t("Message"), render: (r) => r.message ?? "" },
                ]}
              />
            </>
          ) : <EmptyState heading={t("Nothing loaded yet")} body={t("After the load, each record shows here with the target's answer.")} />}
        </Gate>
      </Card>

      <Card title={t("Reconcile")} sub={t("Reads each loaded record back by the key the target holds it under and compares it with what was sent. Reads only.")}>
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
            {recon.undo.reasons.map((why) => <p key={why} className="mx-muted">{why}</p>)}
          </>
        ) : <EmptyState heading={t("Not reconciled yet")} body={t("After the load, reconcile it to see what the target holds.")} />}
      </Card>
    </>
  );
}

function statusText(s: string): string {
  return s === "created" ? t("Created") : s === "updated" ? t("Updated") : s === "failed" ? t("Failed") : s === "skipped" ? t("Skipped") : s === "in_doubt" ? t("Outcome unknown: read it back before resending") : s;
}
