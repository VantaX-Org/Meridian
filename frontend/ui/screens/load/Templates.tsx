"use client";

import { formatInt } from "@/lib/format";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { RoleNote, roleReason, useCan } from "@/lib/permissions";
import { useFixture } from "@/lib/api/v2/fixture";
import {
  checkTemplate, downloadBlankTemplate, downloadTemplateFile, exportTemplate, getTemplateFields, saveTemplateMapping, uploadTemplate,
  type TargetTemplate, type WorkbookReport,
} from "@/lib/api/v2/migration";
import { Button, Card, DataTable, EmptyState, ErrorState, Field, FieldChip, PageHeader, Select, StatTile, useAletheiaScope, useToast, ExportMenu, ImportDialog } from "@/ui/kit";
import { Gate, humanize, when, useBack } from "./common";
import { invalidateLoad, useLoadPlan, useTemplateList } from "./hooks";
import { useCrumbs, Flow } from "@/ui/screens/flow";
import { LoadMode, useLoadMode } from "./LoadMode";
import { CollectionTemplate } from "./CollectionTemplate";
import { SourceProfile } from "./SourceProfile";
import { PackEditor } from "./PackEditor";

type Unmapped = { sheet: string; header: string; id: string; label: string; mandatory: boolean };

/** Target templates: upload a kept workbook, map the columns the dictionary missed, check it, hand it over. */
export function Templates() {
  useInterfaceLang();
  const back = useBack();
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan();
  const mayEdit = can("analyse");
  const mayCheck = can("export");
  const plan = useLoadPlan();
  const mods = (plan.data?.objects ?? []).map((o) => o.module);
  const [pick, setPick] = useState("");
  const mod = pick || (mods.includes("material_master") ? "material_master" : mods[0]) || "material_master";
  const q = useTemplateList(mod);
  const rows = q.data?.templates ?? [];
  const [sel, setSel] = useState<string | null>(null);
  const cur = rows.find((r) => r.id === sel) ?? rows[0];
  const [importing, setImporting] = useState(false);
  const [report, setReport] = useState<WorkbookReport | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const bad = () => toast(t("The action failed"), "bad");
  const load = useLoadMode(cur?.last_fill_at);
  const fields = useQuery({ queryKey: ["ui", "load", fx, "tplfields", mod], queryFn: () => getTemplateFields(mod) });
  const check = useMutation({ mutationFn: (x: TargetTemplate) => checkTemplate(mod, x.id, load.opts), onSuccess: (r) => { setReport(r); toast(t("Template checked"), "good"); }, onError: bad });
  const save = useMutation({ mutationFn: (x: TargetTemplate) => saveTemplateMapping(mod, x.id, { ...x.column_map, ...draft }), onSuccess: () => { setDraft({}); toast(t("Mapping saved"), "good"); invalidateLoad(qc); }, onError: bad });

  const unmapped: Unmapped[] = (cur?.coverage?.sheets ?? []).flatMap((s) => s.unmapped.map((u) => ({ sheet: s.name, ...u })));

  useAletheiaScope({
    key: "load/templates",
    label: t("Asking about target templates"),
    suggestions: [t("Which columns are not mapped?")],
    answer: () => ({ text: t("{n} columns are not mapped in the selected template.", { n: unmapped.length }), evidence: unmapped.slice(0, 5).map((u) => `${u.sheet}: ${u.header}`) }),
  });

  const crumbs = useCrumbs();
  return (
    <>
      <PageHeader crumbs={crumbs("load", t("Load templates"))} stepper={<Flow label={t("Workbook fill")} at={1} steps={[t("Get the template"), t("Fill it"), t("Upload it"), t("Check the load")]} />} back={back}
        title={t("Target templates")}
        context={t("Kept workbooks that the load reads and fills")}
        actions={<>
          <RoleNote may={mayEdit} action="load" />
          <Button variant="primary" disabled={!mayEdit} title={mayEdit ? undefined : roleReason("load")} onClick={() => setImporting(true)}>{t("Upload a template")}</Button>
          <ImportDialog open={importing} onClose={() => setImporting(false)} label={t("Upload a template")} closeLabel={t("Close")}
            accept=".xlsx,.xlsm,.csv" fileLabel={t("Choose a template file")} hint={t("Drop the target workbook.")} target={t("PROD")}
            apply={async (f) => { await uploadTemplate(mod, f, f.name.replace(/\.[^.]+$/, "")); invalidateLoad(qc); return t("Template kept"); }} />
          <ExportMenu label={t("Download a blank template")} formats={[{ id: "xlsx", label: t("Excel workbook") }]} onExport={() => downloadBlankTemplate(mod)} />
        </>}
      />
      <div className="mx-col">
      <div className="mx-links">
        <Field label={t("Object")}><Select value={mod} onChange={(e) => { setPick(e.target.value); setSel(null); setReport(null); }} options={(mods.length ? mods : [mod]).map((m) => ({ value: m, label: `${m} ${humanize(m)}` }))} /></Field>
      </div>
      <CollectionTemplate module={mod} kept={rows} />
      <SourceProfile />
      <PackEditor />
      <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the templates")}>
        {rows.length ? (
          <Card title={t("Kept templates")}>
            <DataTable<TargetTemplate>
              label={t("Kept templates")}
              rows={rows}
              rowKey={(r) => r.id}
              selected={cur?.id}
              onSelect={(r) => { setSel(r.id); setReport(null); setDraft({}); }}
              columns={[
                { key: "n", label: t("Template"), sort: (r) => r.name, render: (r) => r.name },
                { key: "v", label: t("Version"), align: "end", sort: (r) => r.version, render: (r) => r.version },
                { key: "f", label: t("File"), render: (r) => r.filename },
                { key: "c", label: t("Columns matched"), align: "end", sort: (r) => r.coverage?.matched ?? -1, render: (r) => (r.coverage ? `${formatInt(r.coverage.matched)} / ${formatInt(r.coverage.columns)}` : "") },
                { key: "l", label: t("Last filled"), sort: (r) => r.last_fill_at ?? "", render: (r) => when(r.last_fill_at) },
              ]}
            />
          </Card>
        ) : <EmptyState heading={t("No template kept for this object yet")} body={t("Upload the target workbook, or download a blank template to start from.")} />}
      </Gate>
      {cur ? (
        <Card title={cur.name} sub={cur.filename}>
          <div className="mx-links">
            <LoadMode load={load} />
            <Button variant="secondary" onClick={() => check.mutate(cur)} disabled={!mayCheck || check.isPending || !!load.why}
              title={!mayCheck ? roleReason("export") : check.isPending ? t("The check is running.") : load.why || t("Fill the template from the latest run and show what is held. Nothing is stored.")}>{t("Check this template")}</Button>
            <ExportMenu label={t("Download")}
              summary={load.why || (load.mode === "incremental" ? t("The filled files hold only the rows changed since {date}.", { date: load.since }) : t("The filled files hold every record and its full history."))}
              formats={[{ id: "kept", label: t("The kept file"), hint: t("As it was uploaded") }, { id: "filled", label: t("Filled template"), hint: t("With the current fields") }, { id: "csv", label: t("Filled as CSV files"), hint: t("One file per sheet, in a zip") }]}
              onExport={(f) => {
                if (f === "kept") return downloadTemplateFile(mod, cur);
                if (load.why) return Promise.reject(new Error(load.why));
                return exportTemplate(mod, cur, f === "csv" ? "csv" : "xlsx", load.opts);
              }} />
          </div>
          {fields.isError ? <ErrorState heading={t("The target fields could not be loaded")} retryLabel={t("Retry")} onRetry={() => void fields.refetch()} /> : null}
          {unmapped.length ? (
            <DataTable<Unmapped>
              label={t("Columns without a target field")}
              rows={unmapped}
              rowKey={(u) => `${u.sheet}::${u.header}`}
              columns={[
                { key: "s", label: t("Sheet"), render: (u) => u.sheet },
                { key: "h", label: t("Column"), render: (u) => <FieldChip code={u.header} description={u.mandatory ? t("Mandatory") : undefined} /> },
                { key: "m", label: t("Target field"), render: (u) => (
                  <Select aria-label={t("Target field for {col}", { col: u.header })} value={draft[`${u.sheet}::${u.header}`] ?? cur.column_map[`${u.sheet}::${u.header}`] ?? ""} onChange={(e) => setDraft({ ...draft, [`${u.sheet}::${u.header}`]: e.target.value })}
                    options={[{ value: "", label: t("Not mapped") }, ...(fields.data?.fields ?? []).map((f) => ({ value: f.field, label: `${f.field} ${f.description}` }))]} />
                ) },
              ]}
            />
          ) : <EmptyState heading={t("Every column has a target field")} body={t("Nothing to map. Download the template to load.")} />}
          {Object.keys(draft).length ? <div className="mx-actions"><Button variant="primary" onClick={() => save.mutate(cur)} disabled={!mayEdit || save.isPending} title={!mayEdit ? roleReason("load") : save.isPending ? t("Working…") : undefined}>{t("Save the mapping")}</Button></div> : null}
        </Card>
      ) : null}
      {report ? (
        <Card title={t("Check result")}>
          <dl className="mx-tiles">
            <StatTile label={t("Rows")} value={formatInt(report.summary.rows)} note={`${t("Ready")}: ${formatInt(report.summary.ready)}`} />
            <StatTile label={t("Held")} value={formatInt(report.summary.held)} note={`${t("Columns matched")}: ${report.summary.matched_columns} / ${report.summary.columns}`} />
            <StatTile label={t("Mandatory columns unmapped")} value={report.summary.mandatory_unmapped} note={t("Required columns with no source field")} />
          </dl>
          <DataTable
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
        </Card>
      ) : null}
      </div>
    </>
  );
}
