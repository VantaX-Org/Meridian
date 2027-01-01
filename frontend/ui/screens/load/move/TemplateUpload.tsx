"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { formatDate, formatInt } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { errorSentence } from "@/lib/api/v2/client";
import { RoleNote, roleReason, useCan } from "@/lib/permissions";
import {
  moveKeys, uploadMoveTemplate, useMoveTemplates, withdrawMoveTemplate,
  type TemplateCell, type TemplateCheck, type TemplateConflict, type TemplateMerge, type TemplateUpload as Upload,
} from "@/lib/api/next/move";
import { Badge, Button, Card, Confirm, DataTable, EmptyState, ErrorState, FieldChip, FileDrop, Skeleton, StatTile, Toggle, useToast, type Column } from "@/ui/kit";

const kb = (f: File) => formatInt(Math.ceil(f.size / 1024));
const cellKey = (c: TemplateCell) => `${c.sheet}:${c.row}:${c.field}:${c.reason}`;

const cellCols = (): Column<TemplateCell>[] => [
  { key: "sheet", label: t("Sheet"), render: (c) => c.sheet, sort: (c) => c.sheet },
  { key: "row", label: t("Row"), align: "end", render: (c) => <span className="mx-num">{formatInt(c.row)}</span>, sort: (c) => c.row },
  { key: "field", label: t("Column"), render: (c) => <FieldChip code={c.field} />, sort: (c) => c.field },
  { key: "reason", label: t("Why"), render: (c) => c.reason },
];

const conflictCols = (): Column<TemplateConflict>[] => [
  { key: "entity", label: t("Object"), render: (c) => <FieldChip code={c.entity} />, sort: (c) => c.entity },
  { key: "key", label: t("Record"), render: (c) => <span className="mx-mono">{c.key}</span>, sort: (c) => c.key },
  { key: "property", label: t("Field"), render: (c) => <FieldChip code={c.property} />, sort: (c) => c.property },
  { key: "kept", label: t("Kept"), render: (c) => (c.kept === "template" ? t("The template value") : t("The move's own value ({kind})", { kind: c.kept })), sort: (c) => c.kept },
  { key: "policy", label: t("Merge policy"), render: (c) => <FieldChip code={c.policy} /> },
];

/** The check of one file: verdict, counts and every refused cell by sheet, row and column. */
function CheckResult({ r }: { r: TemplateCheck }) {
  const tone = r.verdict === "pass" ? "go" : r.verdict === "warn" ? "watch" : "stop";
  const word = r.verdict === "pass" ? t("Every cell passes") : r.verdict === "warn" ? t("Passes, with cells still to fill") : t("Some cells are refused");
  return (
    <section aria-label={t("Check result")} className="mx-col">
      <p role="status"><Badge tone={tone}>{word}</Badge></p>
      <dl className="mx-tiles">
        <StatTile label={t("Rows")} value={formatInt(r.rows)} note={t("Records the file adds or fills")} />
        <StatTile label={t("Refused cells")} value={formatInt(r.refused_total)} note={t("Never merged into the move")} />
        <StatTile label={t("Cells to fill")} value={formatInt(r.warnings_total)} note={t("Blank where the destination needs a value")} />
        <StatTile label={t("Files")} value={formatInt(r.files ?? 0)} note={t("Taken from the zip")} />
      </dl>
      {r.notes.map((n) => <p key={n} className="mx-muted">{n}</p>)}
      {Object.entries(r.skipped).map(([sheet, why]) => <p key={sheet} className="mx-muted">{t("Sheet {sheet} was not read: {why}", { sheet, why })}</p>)}
      {r.refused.length ? (
        <DataTable<TemplateCell> id="move-template-refused" label={t("Refused cells")} columns={cellCols()} rows={r.refused} rowKey={cellKey} />
      ) : null}
      {r.refused_total > r.refused.length ? <p className="mx-muted">{t("Showing {n} of {m} refused cells.", { n: formatInt(r.refused.length), m: formatInt(r.refused_total) })}</p> : null}
      {r.warnings.length ? (
        <DataTable<TemplateCell> id="move-template-warnings" label={t("Cells to fill")} columns={cellCols()} rows={r.warnings} rowKey={cellKey} />
      ) : null}
    </section>
  );
}

/** Conflicts the merge listed for a steward: where a template value met a different value the move already held. */
function Conflicts({ m }: { m: TemplateMerge }) {
  return (
    <section aria-label={t("Conflicts")} className="mx-col">
      <p className="mx-muted">
        {t("{ins} new records, {fill} cells filled, {rep} replaced, {kept} kept as the move had them.", {
          ins: formatInt(m.inserted), fill: formatInt(m.filled), rep: formatInt(m.replaced), kept: formatInt(m.kept) })}
      </p>
      {m.conflicts.length ? (
        <DataTable<TemplateConflict> id="move-template-conflicts" label={t("Conflicts")} columns={conflictCols()} rows={m.conflicts}
          rowKey={(c) => `${c.entity}:${c.key}:${c.property}:${c.upload}`} />
      ) : <p className="mx-muted">{t("No template value met a different value the move already held.")}</p>}
      {m.conflicts_total > m.conflicts.length ? <p className="mx-muted">{t("Showing {n} of {m} conflicts.", { n: formatInt(m.conflicts.length), m: formatInt(m.conflicts_total) })}</p> : null}
    </section>
  );
}

/** Filled collection templates back into the move: check a file (with the zip of files its file columns name), add
 * what passes, see the conflicts the merge listed, withdraw a file. Adding or withdrawing builds the plan again. */
export function TemplateUpload({ planId, merge }: { planId: string; merge?: TemplateMerge }) {
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan();
  const may = can("upload");
  const list = useMoveTemplates(planId);
  const [file, setFile] = useState<File | null>(null);
  const [zip, setZip] = useState<File | null>(null);
  const [skip, setSkip] = useState(false);
  const [gone, setGone] = useState<Upload | null>(null);
  const refresh = () => { void qc.invalidateQueries({ queryKey: moveKeys.plan(planId) }); };
  const check = useMutation({ mutationFn: () => uploadMoveTemplate(planId, file as File, zip, { checkOnly: true, skipFlagged: false }) });
  const add = useMutation({
    mutationFn: () => uploadMoveTemplate(planId, file as File, zip, { checkOnly: false, skipFlagged: skip }),
    onSuccess: () => { toast(t("Template added. The plan is being built again."), "good"); setFile(null); setZip(null); check.reset(); refresh(); },
  });
  const withdraw = useMutation({
    mutationFn: (u: Upload) => withdrawMoveTemplate(planId, u.id),
    onSuccess: () => { toast(t("Template withdrawn. The plan is being built again."), "good"); refresh(); },
    onError: () => toast(t("The template could not be withdrawn"), "bad"),
  });
  const pick = (set: (f: File | null) => void) => (f: File | null) => { set(f); check.reset(); add.reset(); };
  const refused = check.data?.refused_total ?? 0;
  const blocked = !may ? roleReason("upload") : !file ? t("Choose the filled template first.") : !check.data ? t("Check the file first.")
    : refused && !skip ? t("Some cells are refused. Fix them, or keep the rest of the file.") : undefined;

  const cols: Column<Upload>[] = [
    { key: "file", label: t("File"), render: (u) => u.file_name || t("Unnamed file"), sort: (u) => u.file_name ?? "" },
    { key: "at", label: t("Added"), render: (u) => formatDate(u.uploaded_at), sort: (u) => u.uploaded_at },
    { key: "by", label: t("Added by"), render: (u) => u.uploaded_by ?? t("Unknown") },
    { key: "rows", label: t("Rows"), align: "end", render: (u) => <span className="mx-num">{formatInt(u.report.rows ?? 0)}</span> },
    { key: "sha", label: t("SHA-256"), render: (u) => <span className="mx-mono" title={u.sha256}>{u.sha256.slice(0, 12)}</span> },
    { key: "act", label: t("Action"), render: (u) => (
      <Button disabled={!may || withdraw.isPending} title={may ? undefined : roleReason("upload")} onClick={() => setGone(u)}>{t("Withdraw")}</Button>
    ) },
  ];

  return (
    <Card title={t("Filled collection templates")} sub={t("Data the source does not hold, filled by the business and checked cell by cell before it joins the move.")}>
      <div className="mx-col">
        <RoleNote may={may} action="upload" />
        <FileDrop accept=".xlsx,.xlsm" onFile={pick(setFile)} label={t("Choose the filled template")}
          status={file ? t("{name}, {kb} KB", { name: file.name, kb: kb(file) }) : t("The collection template downloaded for this move, filled from row 3.")} />
        <FileDrop accept=".zip" onFile={pick(setZip)} label={t("Choose the zip of files (optional)")}
          status={zip ? t("{name}, {kb} KB", { name: zip.name, kb: kb(zip) }) : t("Only when a file column names files, such as attachments. Each cell holds a path inside the zip.")} />
        <div className="mx-actions">
          <Button onClick={() => check.mutate()} disabled={!file || check.isPending} title={file ? t("Nothing is kept by a check.") : t("Choose the filled template first.")}>
            {check.isPending ? t("Checking…") : t("Check the file")}
          </Button>
          {refused ? <Toggle label={t("Keep the rest of the file; leave out the refused cells")} checked={skip} onChange={setSkip} /> : null}
          <Button variant="primary" onClick={() => add.mutate()} disabled={!!blocked || add.isPending} title={blocked}>
            {add.isPending ? t("Adding…") : t("Add to the move")}
          </Button>
        </div>
        {check.isPending ? <Skeleton lines={3} label={t("Checking every cell")} /> : null}
        {check.isError ? <ErrorState heading={t("The file could not be checked")} body={errorSentence(check.error, t("Check the file and try again."))} retryLabel={t("Retry")} onRetry={() => check.mutate()} /> : null}
        {add.isError ? <ErrorState heading={t("The file was not added")} body={errorSentence(add.error, t("Check the file and try again."))} retryLabel={t("Retry")} onRetry={() => add.mutate()} /> : null}
        {check.data ? <CheckResult r={check.data} /> : null}
        <h3 className="mx-card-t">{t("In this move")}</h3>
        {list.isLoading ? <Skeleton lines={2} label={t("Loading the templates")} /> : null}
        {list.isError ? <ErrorState heading={t("The templates could not be loaded")} body={t("Try again in a moment.")} retryLabel={t("Retry")} onRetry={() => void list.refetch()} /> : null}
        {list.data && !list.data.length ? <EmptyState heading={t("No template in this move yet")} body={t("Check a filled template above, then add it.")} /> : null}
        {list.data?.length ? <DataTable<Upload> id="move-templates" label={t("Templates in this move")} columns={cols} rows={list.data} rowKey={(u) => u.id} /> : null}
        {merge ? <Conflicts m={merge} /> : null}
      </div>
      <Confirm open={!!gone} danger title={t("Withdraw this template?")} confirmLabel={t("Withdraw")} cancelLabel={t("Cancel")}
        onCancel={() => setGone(null)} onConfirm={() => { if (gone) withdraw.mutate(gone); setGone(null); }}>
        <p>{t("Its rows leave the move and the plan is built again. An approval of the current plan no longer applies.")}</p>
      </Confirm>
    </Card>
  );
}
