"use client";

import { useState, type ReactNode } from "react";
import { buildReport, createSchedule, deleteReportFile, deleteSchedule, downloadReportFile, runScheduleNow, startExport, updateSchedule, type ExportFormat, type ReportSchedule } from "@/lib/api/v2/reports";
import type { ScheduleCadence } from "@/lib/api/reports";
import { formatInt } from "@/lib/format";
import { moduleText } from "@/lib/v2/labels";
import { useCatalogue, useExportOptions, useReportHistory, useScheduleOptions, useSchedules } from "@/lib/v2/admin-queries";
import { useTimeline } from "@/lib/v2/runs-queries";
import { exportRequest } from "@/lib/v2/export-centre";
import { t } from "@/lib/v2/i18n";
import { ActionMenu, Button, Card, Code, Confirm, DataTable, EmptyState, Field, Input, Select, Sheet, Toggle, useSheet, ExportMenu } from "@/ui/kit";
import { Row, Sec, useAct, when } from "./ops/shared";
import { useCan } from "./common";

const kb = (n: number) => `${formatInt(Math.max(1, Math.round(n / 1024)))} KB`;

/** Reports: build a report, find a built one, schedule one, or export a dataset. */
export function Reports({ lead }: { lead?: ReactNode } = {}) {
  const [runId, setRunId] = useState("");
  const [record, setRecord] = useState("");
  const [module, setModule] = useState("");
  const runs = useTimeline(null, 20);
  const runList = runs.data?.runs ?? [];
  // Objects the chosen run checked; with no run chosen, every object any recent run checked (rule catalogue needs no run).
  const mods = [...new Set((runId ? runList.filter((r) => r.id === runId) : runList).flatMap((r) => Object.keys(r.objects ?? {})))].sort();
  const cat = useCatalogue({ version_id: runId || undefined, module: module || undefined, record: record.trim() || undefined });
  const needs = (req: string[]) => (req.includes("run") && !runId ? t("Needs a run first")
    : req.includes("module") && !module ? t("Needs an object") : req.includes("record") ? t("Needs a record") : t("Needs a run first"));
  const hist = useReportHistory();
  const sch = useSchedules();
  const opt = useScheduleOptions();
  const exp = useExportOptions();
  const sheet = useSheet();
  const canAudit = useCan()("view_audit");
  const { run, busy } = useAct("reports");
  const [name, setName] = useState("");
  const [kind, setKind] = useState("");
  const [cadence, setCadence] = useState<ScheduleCadence>("weekly");
  const [time, setTime] = useState("08:00");
  const [dataset, setDataset] = useState("");
  const [edit, setEdit] = useState("");
  const [format, setFormat] = useState<ExportFormat>("xlsx");
  const [drop, setDrop] = useState<{ kind: "file" | "schedule"; id: string; name: string } | null>(null);
  const remove = () => {
    if (!drop) return;
    const d = drop;
    setDrop(null);
    void (d.kind === "file" ? run(() => deleteReportFile(d.id), t("File removed.")) : run(() => deleteSchedule(d.id), t("Schedule removed.")));
  };
  const entries = cat.data ?? [];
  const files = hist.data?.items ?? [];
  const schedules = sch.data ?? [];
  const types = opt.data?.types ?? [];
  const sets = exp.data?.datasets ?? [];
  const ds = dataset || sets[0]?.id || "";
  const k = kind || types[0]?.id || "";
  return (
    <Sec title={t("Reports")} scope="reports" q={[cat, hist, sch, opt, exp]}
      context={t("{n} reports, {m} built files", { n: entries.length, m: hist.data?.total ?? files.length })}
      facts={[t("{n} reports can be built.", { n: entries.length }), t("{n} schedules are set.", { n: schedules.length })]}
      actions={<Button variant="secondary" onClick={() => sheet.open("report")}>{t("Report guide")}</Button>}>
      {lead}
      <Card title={t("Build a report")}>
        <Row>
          <Field label={t("Run")}>
            <Select value={runId} onChange={(e) => setRunId(e.target.value)}
              options={[{ value: "", label: t("No run chosen") }, ...[...runList].reverse().map((r) => ({ value: r.id, label: r.label ?? when(r.run_at) }))]} />
          </Field>
          <Field label={t("Object")} hint={t("The object for the object report and rule catalogue")}>
            <Select value={module} onChange={(e) => setModule(e.target.value)}
              options={[{ value: "", label: t("No object chosen") }, ...mods.map((m) => ({ value: m, label: `${m} ${moduleText(m)}` }))]} />
          </Field>
          <Field label={t("Record")} hint={t("The record number for the record fix sheet")}>
            <Input value={record} onChange={(e) => setRecord(e.target.value)} />
          </Field>
        </Row>
        <DataTable label={t("Reports")} rows={entries} rowKey={(r) => r.id} height={320}
          columns={[
            { key: "name", label: t("Report"), render: (r) => <Code code={r.id} description={r.name} /> },
            { key: "format", label: t("Format"), render: (r) => r.format },
            { key: "about", label: t("About"), render: (r) => r.about },
            { key: "last", label: t("Last built"), render: (r) => (r.last_built_at ? when(r.last_built_at) : t("Never")) },
            { key: "act", label: t("Actions"), render: (r) => (r.url
              ? <Button variant="secondary" disabled={busy} title={busy ? t("Working…") : t("Build this report")} onClick={() => run(() => buildReport(r), t("Report built."))}>{t("Build")}</Button>
              : <span className="mx-muted">{needs(r.requires)}</span>) },
          ]} />
      </Card>
      <div id="built-files"><Card title={t("Built files")}>
        {files.length === 0 ? <EmptyState heading={t("No report has been built yet.")} body={t("Build a report to see it here.")} /> : (
          <DataTable label={t("Built files")} rows={files} rowKey={(r) => r.id} height={320}
            columns={[
              { key: "name", label: t("File"), render: (r) => <Code code={r.kind} description={r.file_name} /> },
              { key: "run", label: t("Run"), render: (r) => r.run_label ?? "" },
              { key: "size", label: t("Size"), align: "end", render: (r) => kb(r.size_bytes) },
              { key: "source", label: t("Source"), render: (r) => (r.source === "schedule" ? t("Schedule") : r.source === "run_now" ? t("Run now") : t("Download")) },
              { key: "at", label: t("Built"), render: (r) => when(r.created_at) },
              { key: "act", label: t("Actions"), render: (r) => (
                <Row>
                  <ExportMenu label={t("Download")} disabled={busy} tip={busy ? t("Working…") : t("Download this file")} formats={[{ id: "file", label: r.file_name }]} onExport={() => downloadReportFile(r.id, r.file_name)} />
                  <ActionMenu label={t("More actions")} items={[
                    ...(r.rebuildable && canAudit ? [{ id: "rebuild", label: t("Rebuild and check"), title: t("Build this file again from its run and compare it with the stored one"), onClick: () => sheet.open("report-rebuild", { id: r.id, name: r.file_name, versionId: r.version_id, runLabel: r.run_label }) }] : []),
                    { id: "del", label: t("Remove"), danger: true, disabled: busy, title: busy ? t("Wait for the last action to finish.") : undefined, onClick: () => setDrop({ kind: "file", id: r.id, name: r.file_name }) }]} />
                </Row>
              ) },
            ]} />
        )}
      </Card></div>
      <div id="report-schedules"><Card title={t("Schedules")}>
        {schedules.length === 0 ? <EmptyState heading={t("No report schedules yet.")} body={t("Add a schedule to send a report on a regular day.")} /> : (
          <DataTable label={t("Report schedules")} rows={schedules} rowKey={(r) => r.id} height={280}
            columns={[
              { key: "name", label: t("Schedule"), render: (r) => <Code code={r.kind} description={r.name} /> },
              { key: "cadence", label: t("Runs"), render: (r) => `${r.cadence} ${r.time_of_day}` },
              { key: "next", label: t("Next run"), render: (r) => (r.enabled ? when(r.next_run_at) : t("Paused")) },
              { key: "last", label: t("Last run"), render: (r) => (r.last_run_at ? `${when(r.last_run_at)} ${r.last_status ?? ""}` : t("Never")) },
              { key: "act", label: t("Actions"), render: (r) => (
                <Row>
                  <Button variant="secondary" disabled={busy} title={busy ? t("Working…") : t("Run this schedule now")} onClick={() => run(() => runScheduleNow(r.id), t("Queued to run now."))}>{t("Run now")}</Button>
                  {r.can_edit && <Button variant="ghost" onClick={() => setEdit(r.id)}>{t("Edit")}</Button>}
                  <ActionMenu label={t("More actions")} items={[{ id: "del", label: t("Remove"), danger: true, disabled: busy, title: busy ? t("Wait for the last action to finish.") : undefined, onClick: () => setDrop({ kind: "schedule", id: r.id, name: r.name }) }]} />
                </Row>
              ) },
            ]} />
        )}
        <Row>
          <Field label={t("Name")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label={t("Report")}><Select value={k} onChange={(e) => setKind(e.target.value)} options={types.map((x) => ({ value: x.id, label: x.name }))} /></Field>
          <Field label={t("Runs")}><Select value={cadence} onChange={(e) => setCadence(e.target.value as ScheduleCadence)} options={[{ value: "daily", label: t("Daily") }, { value: "weekly", label: t("Weekly") }, { value: "monthly", label: t("Monthly") }]} /></Field>
          <Field label={t("Time")}><Input value={time} onChange={(e) => setTime(e.target.value)} /></Field>
          <Button variant="primary" disabled={busy || !name.trim() || !k} title={busy ? t("Working…") : !name.trim() ? t("Enter a name first.") : !k ? t("Choose a report first.") : t("Add this schedule")}
            onClick={() => run(async () => { await createSchedule({ name: name.trim(), kind: k, params: { scope: "latest" }, cadence, time_of_day: time, recipient_user_ids: [], recipient_channel_ids: [], enabled: true }); setName(""); }, t("Schedule added."))}>{t("Add schedule")}</Button>
        </Row>
      </Card></div>
      <Card title={t("Export centre")} sub={t("Write one dataset to a file.")}>
        <Row>
          <Field label={t("Dataset")}><Select value={ds} onChange={(e) => setDataset(e.target.value)} options={sets.map((x) => ({ value: x.id, label: x.name }))} /></Field>
          <Field label={t("Format")}><Select value={format} onChange={(e) => setFormat(e.target.value as ExportFormat)} options={[{ value: "xlsx", label: "XLSX" }, { value: "csv", label: "CSV" }, { value: "json", label: "JSON" }, { value: "pdf", label: "PDF" }]} /></Field>
          <Button variant="primary" disabled={busy || !ds} title={busy ? t("Working…") : !ds ? t("Choose a dataset first.") : t("Start the export")}
            onClick={() => run(() => startExport(exportRequest({ dataset: ds, format, columns: [], system: "", module: "", run: "latest", severity: [], split: "none" })), t("Export queued. The file appears under Built files when it is ready."))}>{t("Start export")}</Button>
        </Row>
      </Card>
      <Confirm danger open={!!drop} title={drop?.kind === "file" ? t("Remove this file?") : t("Remove this schedule?")} confirmLabel={t("Remove")} cancelLabel={t("Cancel")} onCancel={() => setDrop(null)} onConfirm={remove}>
        {t("{name} is removed for everyone. This cannot be undone.", { name: drop?.name ?? "" })}
      </Confirm>
      <Sheet open={!!edit} onClose={() => setEdit("")} label={t("Edit schedule")} closeLabel={t("Close")}>
        {schedules.filter((x) => x.id === edit).map((x) => <EditSchedule key={x.id} s={x} onDone={() => setEdit("")} />)}
      </Sheet>
    </Sec>
  );
}

/** PUT replaces the schedule, so the whole input is sent back with the three fields the person may change. */
export function EditSchedule({ s, onDone }: { s: ReportSchedule; onDone: () => void }) {
  const { run, busy } = useAct("reports");
  const [name, setName] = useState(s.name);
  const [cadence, setCadence] = useState<ScheduleCadence>(s.cadence);
  const [time, setTime] = useState(s.time_of_day);
  const [on, setOn] = useState(s.enabled);
  const save = async () => {
    const body = { name: name.trim(), kind: s.kind, format: s.format, params: s.params, cadence, time_of_day: time, weekday: s.weekday, day_of_month: s.day_of_month, timezone: s.timezone, recipient_user_ids: s.recipient_user_ids, recipient_channel_ids: s.recipient_channel_ids, enabled: on };
    if (await run(() => updateSchedule(s.id, body), t("Schedule saved."))) onDone();
  };
  return (
    <form className="mx-col" onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <p className="mx-muted">{s.summary}</p>
      <Field label={t("Name")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label={t("Runs")}><Select value={cadence} onChange={(e) => setCadence(e.target.value as ScheduleCadence)} options={[{ value: "daily", label: t("Daily") }, { value: "weekly", label: t("Weekly") }, { value: "monthly", label: t("Monthly") }]} /></Field>
      <Field label={t("Time")} hint={t("HH:MM in {zone}.", { zone: s.timezone })}><Input value={time} onChange={(e) => setTime(e.target.value)} /></Field>
      <Toggle label={t("Schedule is on")} checked={on} onChange={setOn} />
      <div><Button variant="primary" type="submit" disabled={busy || !name.trim() || !/^\d{2}:\d{2}$/.test(time)} title={busy ? t("Working…") : !name.trim() ? t("Enter a name first.") : !/^\d{2}:\d{2}$/.test(time) ? t("Enter the time as HH:MM.") : t("Save this schedule")}>{t("Save schedule")}</Button></div>
    </form>
  );
}
