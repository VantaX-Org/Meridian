"use client";

/**
 * Design D reports: library, executive pack, build your own, schedules, built files, weekly digest.
 * Every figure is read from /reports/catalogue, /reports/history, /reports/schedules, /reports/exports/options and the first digest.
 * Gaps: the catalogue has no audience, so the library shows the section count; there is no saved-template backend.
 */
import { useState } from "react";
import { buildReport, createSchedule, downloadDictionaryReport, downloadReportFile, downloadRulesReport, downloadTrendReport, startExport } from "@/lib/api/v2/reports";
import { createShareLink } from "@/lib/api/v2/roles";
import { getDigestHtml, getDigestNumbers, listDigests, sendDigestNow } from "@/lib/api/v2/step10";
import type { ScheduleCadence } from "@/lib/api/reports";
import { exportRequest } from "@/lib/v2/export-centre";
import { useCatalogue, useExportOptions, useReportHistory, useScheduleOptions, useSchedules } from "@/lib/v2/admin-queries";
import { useTimeline } from "@/lib/v2/runs-queries";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { BarList, Button, EmptyState, Field, Input, Select, Sheet, Skeleton, useAletheiaScope, useSheet } from "@/ui/kit";
import { useCan } from "../../admin/common";
import { EditSchedule } from "../../admin/Reports";
import { Row, useAct, when } from "../../admin/ops/shared";
import { useQ } from "../shared";
import { FusionHead, FusionPage, FxCard } from "./FusionShell";

const WEEK = 7 * 24 * 3600 * 1000;

/** Reports built per week for the last eight weeks, oldest first, counted from the built files. */
function weekly(created: string[], now: number): number[] {
  const out = Array<number>(8).fill(0);
  for (const c of created) {
    const age = Math.floor((now - new Date(c).getTime()) / WEEK);
    if (age >= 0 && age < 8) out[7 - age] += 1;
  }
  return out;
}

function NewSchedule({ onDone }: { onDone: () => void }) {
  const opt = useScheduleOptions();
  const { run, busy } = useAct("reports");
  const [name, setName] = useState("");
  const [kind, setKind] = useState("");
  const [cadence, setCadence] = useState<ScheduleCadence>("weekly");
  const [time, setTime] = useState("07:00");
  const types = opt.data?.types ?? [];
  const k = kind || types[0]?.id || "";
  const save = async () => {
    if (await run(() => createSchedule({ name: name.trim(), kind: k, params: { scope: "latest" }, cadence, time_of_day: time, recipient_user_ids: [], recipient_channel_ids: [], enabled: true }), t("Schedule added."))) onDone();
  };
  return (
    <form className="mx-col" onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <Field label={t("Name")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label={t("Report")}><Select value={k} onChange={(e) => setKind(e.target.value)} options={types.map((x) => ({ value: x.id, label: x.name }))} /></Field>
      <Field label={t("Runs")}><Select value={cadence} onChange={(e) => setCadence(e.target.value as ScheduleCadence)} options={[{ value: "daily", label: t("Daily") }, { value: "weekly", label: t("Weekly") }, { value: "monthly", label: t("Monthly") }]} /></Field>
      <Field label={t("Time")} hint={t("HH:MM in the tenant time zone.")}><Input value={time} onChange={(e) => setTime(e.target.value)} /></Field>
      <div><Button variant="primary" type="submit" title={t("Add this schedule")} disabled={busy || !name.trim() || !k || !/^\d{2}:\d{2}$/.test(time)}>{t("Add schedule")}</Button></div>
    </form>
  );
}

export function ReportsFusion() {
  useInterfaceLang();
  const runs = useTimeline(null, 20);
  const runList = runs.data?.runs ?? [];
  const [runId, setRunId] = useState("");
  const latest = runId || runList.at(-1)?.id || "";
  const runLabel = runList.find((r) => r.id === latest)?.label ?? "";
  const cat = useCatalogue({ version_id: latest || undefined });
  const hist = useReportHistory();
  const sch = useSchedules();
  const exp = useExportOptions();
  const [sheetId, setSheetId] = useState<"" | "new" | "edit">("");
  const sheet = { open: (id: "new" | "edit") => setSheetId(id), close: () => setSheetId(""), is: (id: string) => sheetId === id };
  const can = useCan();
  const rebuild = useSheet();
  const { run, busy } = useAct("reports");
  const [dataset, setDataset] = useState("");
  const [moduleId, setModuleId] = useState("");
  const [pdfMod, setPdfMod] = useState("");
  const [off, setOff] = useState<string[]>([]);
  const [edit, setEdit] = useState("");
  const [url, setUrl] = useState("");
  const [frame, setFrame] = useState("");
  const digests = useQ("digests", listDigests);
  const digestId = digests.data?.digests[0]?.id ?? "";
  const num = useQ("digest-numbers", () => getDigestNumbers(digestId), [digestId], digestId !== "");
  const entries = cat.data ?? [];
  const files = hist.data?.items ?? [];
  const schedules = sch.data ?? [];
  const sets = exp.data?.datasets ?? [];
  const ds = sets.find((x) => x.id === dataset) ?? sets[0];
  const mods = [...new Set(runList.filter((r) => r.id === latest).flatMap((r) => Object.keys(r.objects ?? {})))].sort();
  const pm = mods.includes(pdfMod) ? pdfMod : mods[0] ?? "";
  const cols = ds?.columns.filter((c) => !off.includes(c.key)).map((c) => c.key) ?? [];
  const d = num.data;
  const exec = entries.find((e) => e.id === "executive");
  const board = entries.find((e) => e.id === "board");
  const bars = weekly(files.map((f) => f.created_at), Math.max(0, ...files.map((f) => new Date(f.created_at).getTime())) || 0);
  const max = Math.max(1, ...bars);
  const loading = cat.isLoading || hist.isLoading || sch.isLoading;
  const title = entries.length
    ? t("{count} reports are ready for {run}. {sched} go out on a schedule.", { count: String(entries.length), run: runLabel || t("the latest run"), sched: String(schedules.length) })
    : t("No report is ready yet.");

  useAletheiaScope({
    key: "insights/reports", label: t("Asking about reports"), suggestions: [t("Which report should I send?")],
    answer: () => ({ text: t("{n} reports can be built, {m} schedules are set, {f} files are built.", { n: entries.length, m: schedules.length, f: files.length }) }),
  });

  const queue = (format: "xlsx" | "pdf") => run(() => startExport(exportRequest({ dataset: ds?.id ?? "", format, columns: cols.length === ds?.columns.length ? [] : cols, system: "", module: moduleId, run: "latest", severity: [], split: "none" })),
    t("Export queued. The file appears under Built files when it is ready."));
  const toggle = (key: string) => setOff((o) => (o.includes(key) ? o.filter((x) => x !== key) : [...o, key]));

  return (
    <FusionPage>
      <FusionHead eyebrow={t("Insights, reports")} title={title}
        lead={t("Pick a report, choose the run and the format, and Meridian builds it. Every report is the same figures you see on screen, with the run and the time it was built printed on each page.")} />
      {loading ? <Skeleton lines={8} label={t("Loading {screen}", { screen: t("Reports") })} /> : (
        <>
          <div className="fx-row" data-cols="3">
            <FxCard title={t("Report library")} action={
              <Select aria-label={t("Run")} title={t("Choose the run the reports are built for")} value={latest} onChange={(e) => setRunId(e.target.value)}
                options={[...runList].reverse().map((r) => ({ value: r.id, label: r.label ?? when(r.run_at) }))} />}>
              {entries.length === 0 ? <EmptyState heading={t("No reports are available")} body={t("Reports appear once a run has been scored.")} /> : (
                <table className="fx-tbl" data-stack="">
                  <thead><tr><th>{t("Report")}</th><th>{t("Sections")}</th><th>{t("Pages")}</th><th>{t("Format")}</th><th><span className="mx-sr">{t("Actions")}</span></th></tr></thead>
                  <tbody>
                    {entries.map((r) => (
                      <tr key={r.id}>
                        <td><strong>{r.name}</strong><small>{r.about}</small></td>
                        <td>{r.sections.length}</td>
                        <td>{r.page_estimate > 0 ? r.page_estimate : t("n/a")}</td>
                        <td><span className="fx-tag">{r.format}</span></td>
                        <td className="fx-end">
                          <Button variant="secondary" disabled={busy || !r.url} title={r.url ? t("Build {name} now", { name: r.name }) : t("This report needs a run, an object or a record first")}
                            onClick={() => run(() => buildReport(r), t("Report built."))}>{t("Build")}</Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              <p className="fx-group">{t("Reference PDFs")}</p>
              <Field label={t("Object")}>
                <Select value={pm} title={t("Choose the object the rule catalogue and the data dictionary cover")} onChange={(e) => setPdfMod(e.target.value)}
                  options={mods.map((m) => ({ value: m, label: m }))} />
              </Field>
              <div className="fx-actions">
                <Button variant="secondary" disabled={busy || !latest} title={t("Download the score trend over the last 12 runs of this run as a PDF")}
                  onClick={() => run(() => downloadTrendReport(latest), t("Report downloaded."))}>{t("Trend PDF")}</Button>
                <Button variant="secondary" disabled={busy || !pm} title={t("Download the rule catalogue of this object as a PDF")}
                  onClick={() => run(() => downloadRulesReport(pm), t("Report downloaded."))}>{t("Rules PDF")}</Button>
                <Button variant="secondary" disabled={busy} title={t("Download the SAP tables and fields Meridian reads for this object as a PDF")}
                  onClick={() => run(() => downloadDictionaryReport(pm || undefined), t("Report downloaded."))}>{t("Dictionary PDF")}</Button>
              </div>
            </FxCard>

            <FxCard title={t("Executive pack")} sub={d ? d.name : t("The numbers a digest is built from")}>
              {d ? (
                <div className="fx-pack">
                  <small>{t("{tenant}, built {when}", { tenant: d.tenant, when: when(d.generated_at) })}</small>
                  <strong>{d.landscape.text}</strong>
                  <BarList label={t("Score moves")} items={d.score_moves.map((m) => ({ id: `${m.system}-${m.module}`, label: `${m.module} ${m.system}`, value: m.after, display: `${m.before} ${t("to")} ${m.after}`, sev: m.delta < 0 ? "critical" : undefined }))} />
                </div>
              ) : <EmptyState heading={t("No digest is set up")} body={t("Add a digest under People to see the executive pack here.")} />}
              <div className="fx-actions">
                <Button variant="primary" disabled={busy || !exec?.url} title={t("Build the executive pack as a PDF")} onClick={() => exec && run(() => buildReport(exec), t("Report built."))}>{t("Download PDF")}</Button>
                <Button variant="secondary" disabled={busy || !board?.url} title={t("Build the board pack")} onClick={() => board && run(() => buildReport(board), t("Report built."))}>{t("Board pack")}</Button>
                <Button variant="secondary" disabled={busy || !can("export")} title={t("Create a view-only link that works for 7 days")}
                  onClick={() => run(async () => { setUrl((await createShareLink("/reports", {}, 7, t("Reports"))).url); }, t("Link created."))}>{t("Share a link")}</Button>
              </div>
              {url ? <Input readOnly aria-label={t("Share link")} value={url} onFocus={(e) => e.currentTarget.select()} /> : null}
              <p className="fx-note">{t("A shared link shows this page only, works for 7 days and is view-only.")}</p>
            </FxCard>

            <FxCard title={t("Build your own")} sub={t("Choose the parts. Meridian queues the export and tells you when it is ready.")}>
              <Row>
                <Field label={t("Dataset")}>
                  <Select value={ds?.id ?? ""} title={t("Choose what the export contains")} onChange={(e) => { setDataset(e.target.value); setOff([]); }} options={sets.map((x) => ({ value: x.id, label: x.name }))} />
                </Field>
                {ds?.filters.includes("module") ? (
                  <Field label={t("Object")}>
                    <Select value={moduleId} title={t("Limit the export to one object")} onChange={(e) => setModuleId(e.target.value)}
                      options={[{ value: "", label: t("All scored objects") }, ...mods.map((m) => ({ value: m, label: m }))]} />
                  </Field>
                ) : null}
              </Row>
              <p className="fx-group">{t("Columns")}</p>
              <ul className="fx-checks">
                {(ds?.columns ?? []).map((c) => (
                  <li key={c.key}><label><input type="checkbox" checked={!off.includes(c.key)} onChange={() => toggle(c.key)} title={t("Include {name} in the export", { name: c.header })} />{c.header}</label></li>
                ))}
              </ul>
              <div className="fx-actions">
                <Button variant="primary" disabled={busy || !ds?.pdf || cols.length === 0 || !can("export")} title={ds?.pdf ? t("Queue the export as a PDF") : t("This dataset has no PDF")} onClick={() => void queue("pdf")}>{t("Queue PDF")}</Button>
                <Button variant="secondary" disabled={busy || !ds || cols.length === 0 || !can("export")} title={t("Queue the export as an Excel file")} onClick={() => void queue("xlsx")}>{t("Queue Excel")}</Button>
              </div>
              <p className="fx-note">{t("Saved report templates have no backend yet. This panel uses the export options only.")}</p>
            </FxCard>
          </div>

          <div className="fx-row" data-cols="3b">
            <FxCard title={t("Schedules")} action={<Button variant="secondary" title={t("Add a report schedule")} onClick={() => sheet.open("new")}>{t("New schedule")}</Button>}>
              {schedules.length === 0 ? <EmptyState heading={t("No report schedules yet.")} body={t("Add a schedule to send a report on a regular day.")} /> : (
                <table className="fx-tbl" data-stack="">
                  <thead><tr><th>{t("Report")}</th><th>{t("When")}</th><th>{t("Goes to")}</th><th><span className="mx-sr">{t("Actions")}</span></th></tr></thead>
                  <tbody>
                    {schedules.map((s) => (
                      <tr key={s.id}>
                        <td><strong>{s.name}</strong><small>{s.format}</small></td>
                        <td>{s.enabled ? s.summary : t("Paused")}</td>
                        <td>{t("{n} people, {m} channels", { n: s.recipient_user_ids.length, m: s.recipient_channel_ids.length })}</td>
                        <td className="fx-end"><Button variant="ghost" disabled={!s.can_edit} title={t("Edit this schedule")} onClick={() => { setEdit(s.id); sheet.open("edit"); }}>{t("Edit")}</Button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </FxCard>

            <FxCard title={t("Built and delivered")} sub={t("Reports built per week, last 8 weeks, and the latest files.")}>
              <div className="fx-wk" role="img" aria-label={t("Reports built per week")}>
                {bars.map((n, i) => <div key={i}>{n}<i style={{ height: `${(n / max) * 100}%` }} /></div>)}
              </div>
              <div className="fx-wkx"><span>{t("Week {n}", { n: 1 })}</span><span>{t("Week {n}", { n: 8 })}</span></div>
              {files.length === 0 ? <EmptyState heading={t("No report has been built yet.")} body={t("Build a report to see it here.")} /> : (
                <table className="fx-tbl" data-stack="">
                  <thead><tr><th>{t("File")}</th><th>{t("Built")}</th><th>{t("By")}</th><th><span className="mx-sr">{t("Actions")}</span></th></tr></thead>
                  <tbody>
                    {files.slice(0, 5).map((f) => (
                      <tr key={f.id}>
                        <td><strong>{f.name}</strong><small>{f.run_label ?? ""} <span className="fx-tag">{f.format}</span></small></td>
                        <td>{when(f.created_at)}</td>
                        <td>{f.created_by_label ?? t("Schedule")}</td>
                        <td className="fx-end"><Button variant="ghost" disabled={busy} title={t("Download {name}", { name: f.file_name })} onClick={() => run(() => downloadReportFile(f.id, f.file_name).then(() => undefined), t("Report opened."))}>{t("Download")}</Button>
                          {f.rebuildable && can("view_audit") ? <Button variant="ghost" title={t("Build this file again from its run and compare it with the stored one")} onClick={() => rebuild.open("report-rebuild", { id: f.id, name: f.file_name, versionId: f.version_id, runLabel: f.run_label })}>{t("Rebuild and check")}</Button> : null}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </FxCard>

            <FxCard title={t("Weekly digest")} sub={t("A short mail in plain words, sent after each scoring.")}>
              {d ? <div className="fx-pack"><strong>{t("This week in Meridian")}</strong><span>{d.landscape.text}</span></div> : <EmptyState heading={t("No digest is set up")} body={t("Add a digest under People to see the executive pack here.")} />}
              {frame ? <iframe className="fx-frame" sandbox="" title={t("Digest preview")} srcDoc={frame} /> : null}
              <div className="fx-actions">
                <Button variant="secondary" disabled={busy || !digestId} title={t("Show the digest as its mail would read now")} onClick={() => run(async () => { setFrame(await getDigestHtml(digestId)); }, t("Preview ready."))}>{t("Preview")}</Button>
                <Button variant="secondary" disabled={busy || !digestId || !can("export")} title={t("Send the digest to its recipients now")} onClick={() => run(() => sendDigestNow(digestId), t("Digest sent."))}>{t("Send now")}</Button>
              </div>
            </FxCard>
          </div>
        </>
      )}
      <Sheet open={sheet.is("new")} onClose={sheet.close} label={t("New schedule")} closeLabel={t("Close")}><NewSchedule onDone={sheet.close} /></Sheet>
      <Sheet open={sheet.is("edit")} onClose={sheet.close} label={t("Edit schedule")} closeLabel={t("Close")}>
        {schedules.filter((x) => x.id === edit).map((x) => <EditSchedule key={x.id} s={x} onDone={sheet.close} />)}
      </Sheet>
    </FusionPage>
  );
}
