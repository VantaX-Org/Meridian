"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatInt } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { roleReason, useCan } from "@/lib/permissions";
import { useFixture } from "@/lib/api/v2/fixture";
import { errorSentence } from "@/lib/api/v2/client";
import {
  decideLoad, downloadStagingTemplate, draftStagingUndo, generateStagingRules, getLoadApproval, getMappingPacks, getStagingReconcile,
  reconcileStaging, type StagingReconcile, type StagingRulesOut,
} from "@/lib/api/v2/migration";
import { Button, Card, DataTable, EmptyState, Field, FieldChip, FileDrop, Input, Select, StatTile, Stepper, useToast } from "@/ui/kit";
import { Gate, when } from "./common";
import { invalidateLoad } from "./hooks";
import { StagingLoad } from "./RunExtras";

const GAPS_SHOWN = 5;
const ROWS_SHOWN = 100;

/** The reasons a refused undo carries (`detail.reasons`), else its sentence. */
function undoRefusal(e: unknown): string {
  const d = (e as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail as { message?: string; reasons?: string[] } | string | undefined;
  if (d && typeof d === "object") return [d.message, ...(d.reasons ?? [])].filter(Boolean).join(" ");
  return errorSentence(e, t("The undo could not be drafted"));
}

/**
 * The four-eyes approval of the run's last checked filled workbook, read from the server so the approver, on another
 * browser, sees which file they approve: its name, the start of its sha256, its rows per table and its dry-run
 * findings. The approval names those bytes; the server refuses to load any other file with it.
 */
export function WorkbookApproval({ id, records = false }: { id: string; records?: boolean }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const ok = useCan()("approve");
  const [comment, setComment] = useState("");
  const q = useQuery({ queryKey: ["ui", "load", fx, "approval", id], queryFn: () => getLoadApproval(id) });
  const w = q.data?.workbook ?? null;
  const decide = useMutation({
    mutationFn: (d: "approved" | "rejected") => decideLoad(id, d, comment || undefined, w?.sha256),
    onSuccess: (_r, d) => { toast(d === "approved" ? t("Workbook approved") : t("Workbook rejected"), "good"); setComment(""); },
    onError: (e) => toast(errorSentence(e, t("The decision could not be saved. The user who sent the workbook cannot decide it.")), "bad"),
    onSettled: () => void invalidateLoad(qc),
  });
  const title = !ok ? roleReason("approve") : decide.isPending ? t("Working…") : undefined;
  return (
    <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the workbook approval")}>
      {w ? (
        <>
          <dl className="mx-tiles">
            <StatTile label={records ? t("Records") : t("Workbook")} value={<span title={w.name}>{w.name}</span>} note={t("Checked {d} by {who}", { d: when(w.uploaded_at), who: w.uploaded_by_label || t("Unknown") })} />
            <StatTile label={records ? t("Records fingerprint") : t("File fingerprint")} value={<code className="mx-code" title={w.sha256}>{w.sha256.slice(0, 12)}</code>} note={records ? t("SHA-256 of the records as checked") : t("SHA-256 of the file's bytes")} />
            <StatTile label={t("Dry-run findings")} value={w.ok ? t("Ready") : t("Not ready")}
              note={t("{f, plural, one {# table fails} other {# tables fail}}; {e, plural, one {# blocking finding} other {# blocking findings}}, {n, plural, one {# warning} other {# warnings}}", { f: w.checks_failed, e: w.target_errors, n: w.target_warnings })} />
            <StatTile label={t("Approval of this file")} value={w.decision === "approved" ? (w.decided_by_label || t("Approved")) : w.decision === "rejected" ? t("Rejected") : t("Waiting")} note={when(w.decided_at)} />
          </dl>
          <DataTable<[string, number]>
            label={records ? t("Records per entity set") : t("Rows per table in the workbook")}
            rows={Object.entries(w.tables)}
            rowKey={([tb]) => tb}
            columns={[
              { key: "t", label: records ? t("Entity set") : t("Table"), render: ([tb]) => <FieldChip code={tb} /> },
              { key: "r", label: t("Rows"), align: "end", sort: ([, n]) => n, render: ([, n]) => formatInt(n) },
            ]}
          />
          {w.comment ? <p className="mx-muted">{w.comment}</p> : null}
          {!w.decision ? (
            <div className="mx-links">
              <Input aria-label={t("Comment")} placeholder={t("Comment")} value={comment} onChange={(e) => setComment(e.target.value)} />
              <Button variant="primary" onClick={() => decide.mutate("approved")} disabled={!ok || decide.isPending} title={title}>{records ? t("Approve these records") : t("Approve this workbook")}</Button>
              <Button onClick={() => decide.mutate("rejected")} disabled={!ok || decide.isPending} title={title}>{records ? t("Reject these records") : t("Reject this workbook")}</Button>
            </div>
          ) : null}
        </>
      ) : records ? <EmptyState heading={t("No records checked yet")} body={t("Run the dry run on the records. A second user then approves those exact records.")} />
        : <EmptyState heading={t("No workbook checked yet")} body={t("Drop the filled workbook and let its dry run finish. A second user then approves that exact file.")} />}
    </Gate>
  );
}

/**
 * The whole load into an ECC or S/4HANA target through its Migration Cockpit object: the target's rules from its DDIC,
 * the collection template, the filled workbook, the checked and approved load into the staging tables, then the
 * read-back and the undo draft. Every write keeps the server's guards; this screen only calls them.
 */
export function CockpitLoad({ id }: { id: string }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan();
  const [object, setObject] = useState("");
  const [template, setTemplate] = useState<File | null>(null);
  const [filled, setFilled] = useState<File | null>(null);
  const [pack, setPack] = useState("");
  const [rules, setRules] = useState<StagingRulesOut | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [undo, setUndo] = useState("");
  const mo = object.trim() || undefined;
  const packs = useQuery({ queryKey: ["ui", "load", fx, "mapping-packs"], queryFn: getMappingPacks, staleTime: 60000 });
  const recon = useQuery({ queryKey: ["load", fx, "staging-recon", id], queryFn: () => getStagingReconcile(id), retry: false });
  const gen = useMutation({
    mutationFn: () => generateStagingRules(id, { template, migrationObject: mo }),
    onSuccess: (r) => { setRules(r); toast(t("Target rules generated"), "good"); void qc.invalidateQueries({ queryKey: ["load", fx, "staging", id] }); },
    onError: (e) => toast(errorSentence(e, t("The target rules could not be generated")), "bad"),
  });
  const tpl = useMutation({
    mutationFn: () => downloadStagingTemplate(id, { template, pack: pack || undefined, migrationObject: mo }),
    onSuccess: () => toast(t("Template downloaded"), "good"),
    onError: (e) => toast(errorSentence(e, t("The template could not be built")), "bad"),
  });
  const rec = useMutation({
    mutationFn: () => reconcileStaging(id, filled),
    onSuccess: (r) => { qc.setQueryData(["load", fx, "staging-recon", id], { result: r }); toast(t("Reconciliation finished"), "info"); },
    onError: (e) => toast(errorSentence(e, t("The reconciliation failed")), "bad"),
  });
  const und = useMutation({
    mutationFn: () => draftStagingUndo(id),
    onSuccess: (r) => setUndo(t("Draft undo batch {b} holds {n, plural, one {# change} other {# changes}}. A second person approves and sends it.", { b: r.batch_id, n: r.items })),
    onError: (e) => setUndo(undoRefusal(e)),
  });
  const r: StagingReconcile | null = recon.data?.result ?? null;
  const steps = [
    { id: "rules", label: t("Target rules"), state: rules ? "done" as const : undefined },
    { id: "template", label: t("Collection template"), optional: true, state: tpl.isSuccess ? "done" as const : undefined },
    { id: "filled", label: t("Filled workbook"), optional: true, state: filled ? "done" as const : undefined },
    { id: "load", label: t("Check and load"), state: loaded ? "done" as const : undefined },
    { id: "recon", label: t("Reconcile"), state: r ? "done" as const : undefined },
  ];
  const current = r ? 4 : loaded ? 4 : filled ? 3 : rules ? 1 : 0;
  const gaps = rules?.gaps ?? [];
  return (
    <>
      <Stepper label={t("Load through the Migration Cockpit")} size="compact" current={current} steps={steps} />
      <Field label={t("Migration object")} hint={t("As the Migration Cockpit names it. Leave it blank for every object of the project.")}>
        <Input value={object} onChange={(e) => setObject(e.target.value)} placeholder={t("Every object")} />
      </Field>

      <Card title={t("Target rules")} sub={t("Generated from the target's own dictionary and the object's staging tables; they judge every record before the load")}>
        <FileDrop accept=".xml,.xlsx,.xls" label={t("The project's Cockpit template (optional)")}
          status={template ? template.name : t("Drop the template downloaded from the Migration Cockpit, or choose a file. Its Field List marks the mandatory fields.")}
          onFile={setTemplate} />
        <div className="mx-links">
          <Button onClick={() => gen.mutate()} disabled={!can("manage_systems") || gen.isPending}
            title={!can("manage_systems") ? roleReason("manage_systems") : gen.isPending ? t("Reading the target's staging tables.") : t("Reads the target only. Nothing is written.")}>
            {gen.isPending ? t("Working…") : t("Generate the target rules")}
          </Button>
        </div>
        {rules ? (
          <>
            <p className="mx-muted">{t("{s, plural, one {# staging table} other {# staging tables}} read; {m, plural, one {# mandatory field} other {# mandatory fields}} from the template.", { s: rules.staging_tables, m: rules.mandatory })}</p>
            {gaps.length ? (
              <ul className="mx-muted">
                {gaps.slice(0, GAPS_SHOWN).map((g) => <li key={g}>{g}</li>)}
                {gaps.length > GAPS_SHOWN ? <li>{t("{n} more gaps", { n: gaps.length - GAPS_SHOWN })}</li> : null}
              </ul>
            ) : null}
          </>
        ) : null}
      </Card>

      <Card title={t("Collection template")} sub={t("The object's layout with help and dropdowns from the target; the run's cleaned records written in")}>
        <div className="mx-links">
          <Field label={t("Prefill through")}>
            <Select value={pack} onChange={(e) => setPack(e.target.value)} disabled={packs.isError}
              options={[{ value: "", label: t("The run's cleaned tables as they are") }, ...(packs.data?.packs ?? []).map((p) => ({ value: p.pack, label: p.title || p.pack }))]} />
          </Field>
          <Button onClick={() => tpl.mutate()} disabled={!can("export") || tpl.isPending}
            title={!can("export") ? roleReason("export") : template ? t("Laid out as the Cockpit template above.") : t("Laid out as the object's staging tables in the target.")}>
            {tpl.isPending ? t("Working…") : t("Download the template")}
          </Button>
        </div>
        {packs.isError ? <p className="mx-muted">{t("The mapping packs could not be loaded, so the template comes without prefill.")}</p> : null}
      </Card>

      <Card title={t("Filled workbook")} sub={t("Load the filled collection workbook in place of the run's cleaned tables")}>
        <FileDrop accept=".xlsx" label={t("The filled collection workbook")}
          status={filled ? filled.name : t("Drop the filled workbook of this run here, or choose a file")}
          onFile={(f) => { setFilled(f); setLoaded(false); }} />
        {filled ? (
          <div className="mx-links">
            <Button onClick={() => setFilled(null)}>{t("Load the run's cleaned tables instead")}</Button>
          </div>
        ) : null}
      </Card>

      <Card title={t("Workbook approval")} sub={t("A second user approves the exact file checked last; a changed file needs a new approval")}>
        <WorkbookApproval id={id} />
      </Card>

      <Card title={t("Check and load")} sub={filled ? t("Checks and loads the filled workbook") : t("Checks and loads the run's cleaned tables")}>
        <StagingLoad id={id} filled={filled} migrationObject={mo} onLoaded={() => setLoaded(true)} />
      </Card>

      <Card title={t("Reconcile")} sub={t("Reads the staging tables back by their keys and compares each record with what was sent. Reads only.")}>
        <div className="mx-links">
          <Button onClick={() => rec.mutate()} disabled={!can("apply") || rec.isPending}
            title={!can("apply") ? roleReason("apply") : filled ? t("Compared with the filled workbook.") : t("Compared with the run's cleaned tables.")}>
            {rec.isPending ? t("Working…") : t("Reconcile the load")}
          </Button>
          <Button onClick={() => und.mutate()} disabled={!can("apply") || und.isPending || !r}
            title={!can("apply") ? roleReason("apply") : !r ? t("Reconcile the load first.") : t("Drafts a batch for a second person to approve. Nothing is written here.")}>
            {t("Draft an undo")}
          </Button>
        </div>
        {undo ? <p role="status" className="mx-muted">{undo}</p> : null}
        <Gate loading={recon.isLoading} error={recon.isError} retry={() => void recon.refetch()} what={t("the reconciliation")}>
          {r ? (
            <>
              <dl className="mx-tiles">
                <StatTile label={t("Records sent")} value={formatInt(r.summary.records)} note={r.source === "filled" ? t("From the filled workbook") : t("From the run's cleaned tables")} />
                <StatTile label={t("Found in staging")} value={formatInt(r.summary.found)} note={`${t("Missing")}: ${formatInt(r.summary.missing)}`} />
                <StatTile label={t("Records that differ")} value={formatInt(r.summary.records_with_diffs)} note={t("Reconciled {d}", { d: when(r.at) })} />
                <StatTile label={t("Undoable")} value={formatInt(r.undo.items)} note={`${t("Not undoable")}: ${formatInt(r.undo.not_undoable)}`} />
              </dl>
              {Object.entries(r.summary.unreadable_tables ?? {}).map(([tb, why]) => <p key={tb} className="mx-muted"><FieldChip code={tb} description={why} /></p>)}
              {r.undo.reasons.map((why) => <p key={why} className="mx-muted">{why}</p>)}
              {r.records.some((x) => x.found === false || x.diff_fields.length) ? (
                <DataTable<StagingReconcile["records"][number]>
                  label={t("Records missing or different")}
                  rows={r.records.filter((x) => x.found === false || x.diff_fields.length).slice(0, ROWS_SHOWN)}
                  rowKey={(x) => `${x.module}|${x.record_key}`}
                  columns={[
                    { key: "s", label: t("Staging table"), render: (x) => <FieldChip code={x.module} /> },
                    { key: "k", label: t("Record"), render: (x) => <code className="mx-code">{x.record_key}</code> },
                    { key: "f", label: t("Found"), render: (x) => (x.found ? t("Yes") : t("No")) },
                    { key: "d", label: t("Fields that differ"), render: (x) => x.diff_fields.join(", ") },
                  ]}
                />
              ) : <EmptyState heading={t("Every record is in staging as sent")} body={t("No record is missing and no field differs.")} />}
              {r.records_truncated ? <p className="mx-muted">{t("The first {n} records are kept; the counts above cover them all.", { n: formatInt(r.records.length) })}</p> : null}
            </>
          ) : <EmptyState heading={t("Not reconciled yet")} body={t("After a load into staging, reconcile it to see what the staging tables hold.")} />}
        </Gate>
      </Card>
    </>
  );
}
