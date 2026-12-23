"use client";

import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { moduleText } from "@/lib/v2/labels";
import { useUrlParam } from "@/lib/v2/hooks";
import { formatDate, formatDuration, formatInt } from "@/lib/format";
import { analyseRun, archiveRuns, cappedReads, downloadRunReport, getRuleTrend, pinBaseline, restoreRuns } from "@/lib/api/v2/runs";
import { downloadReconciliation, exportRunSteps, getRunSteps, renameRun, rerunAgents, streamRunEvents, type RunEvent } from "@/lib/api/v2/run-ops";
import { purgeVersion } from "@/lib/api/v2/admin";
import { downloadConfigMatches, getConfigMatches } from "@/lib/api/v2/config";
import { MatchSummary, RootCauseSheet } from "./ConfigDetail";
import { exportVersionProfile, getProfile } from "@/lib/api/v2/profile";
import { SplitCapped } from "./SplitCapped";
import { MinedDependencies } from "./MinedDependencies";
import { baselineRefusalOf, getSemanticTypes, getVersionChanges, putSemanticType, type SemanticColumn, type SemanticType, type TableChange, type VersionChanges } from "@/lib/api/v2/step9";
import { getRunPrediction } from "@/lib/api/v2/step10";
import { useWorkGroups } from "@/lib/v2/object-queries";
import { useObjectCycle, useRun, useRunsPage } from "@/lib/api/next/runs";
import {
  ActionMenu, AletheiaInline, Button, Card, Confirm, DataTable, EmptyState, ErrorState, FieldChip, Field, Input, PageHeader, ScoreWaterfall, Select, Skeleton, StatTile, CycleStepper, Tabs, TrendArea,
  useAletheia, useAletheiaScope, useSheet, useToast, type Column, ExportMenu } from "@/ui/kit";
import { answer } from "./answers";
import { JobHairline } from "./JobHairline";
import { CarryStats, Replays } from "./Replays";
import { getSnapshotManifest } from "@/lib/api/v2/replay";
import { Modules, StatusPill } from "./Runs";
import { isLive, liveStep, modulesOf, runPath, runScore, runTitle, scoreText, sourceLabel, statusLabel, when } from "./util";
import "./runs.css";
import { useCrumbs } from "@/ui/screens/flow";

const TABS = ["overview", "profile", "config"] as const;
type Tab = (typeof TABS)[number];
const SEM: SemanticType[] = ["iban", "eu_vat", "email", "url", "date", "phone", "postcode", "country", "currency_amount", "person_name"];

const classText = (c: string) => (c === "data_error" ? t("Data error") : c === "config_deviation" ? t("Configuration deviation") : t("Unclear"));
const secs = (s: number | null) => (s == null ? t("n/a") : formatDuration(s * 1000));

function Cycle({ id, module, status }: { id: string; module: string; status: string }) {
  const { cycle } = useObjectCycle(id, module);
  return <CycleStepper label={t("Cycle steps")} step={liveStep(cycle?.step ?? null, isLive(status))} labels={{ pull: t("Pull"), clean: t("Clean"), upload: t("Upload"), score: t("Re-score"), compare: t("Compare") }} />;
}

function Steps({ id, status }: { id: string; status: string }) {
  const q = useQuery({ queryKey: ["next", "run", id, "steps", useFixture()], queryFn: () => getRunSteps(id) });
  if (q.isLoading) return <Skeleton lines={4} label={t("Loading the steps")} />;
  const steps = q.data?.steps ?? [];
  if (q.isError) return <ErrorState heading={t("The steps could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  if (!steps.length) return isLive(status)
    ? <EmptyState heading={t("No steps recorded yet")} body={t("The steps appear when the run starts working.")} />
    : <EmptyState heading={t("No steps recorded")} body={status === "extracted" ? t("This run only pulled the data. Analyse it to score it and record its steps.") : t("This run finished before steps were recorded.")} />;
  const cols: Column<(typeof steps)[number]>[] = [
    { key: "n", label: t("Step"), render: (s) => <span className="rn-num">{s.step_number}</span> },
    { key: "name", label: t("What it did"), render: (s) => s.step_name },
    { key: "status", label: t("Status"), render: (s) => <StatusPill s={s.status} /> },
    { key: "dur", label: t("Took"), align: "end", render: (s) => <span className="rn-num">{s.duration_ms == null ? t("n/a") : formatDuration(s.duration_ms)}</span> },
    { key: "err", label: t("Problem"), render: (s) => s.error_detail ?? "" },
  ];
  const save = <ExportMenu label={t("Download the steps")} formats={[{ id: "csv", label: t("CSV file") }, { id: "xlsx", label: t("Excel workbook") }]} onExport={(f) => exportRunSteps(id, f as "csv" | "xlsx")} />;
  return <Card title={t("Steps")} sub={t("{n, plural, one {# step} other {# steps}}", { n: steps.length })} action={save}><DataTable columns={cols} rows={steps} rowKey={(s) => String(s.step_number)} label={t("Steps")} height={280} /></Card>;
}

/** The change log's since is SAP's YYYYMMDD; a dry run's is a timestamp. */
const sinceText = (s: string) => (/^\d{8}$/.test(s) ? formatDate(`${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6)}`, "date") : when(s));
const pullModeText = (c: VersionChanges | undefined) => (!c ? t("n/a") : c.delta ? t("Changes only") : t("Full"));
const num = (v: number | null) => <span className="rn-num">{v == null ? t("n/a") : formatInt(v)}</span>;

function Changes({ q, modules }: { q: ReturnType<typeof useChanges>; modules: string[] }) {
  const c = q.data;
  const objects = modules.map(moduleText).join(", ");
  const cols: Column<TableChange>[] = [
    { key: "table", label: t("Table"), render: (r) => <FieldChip code={r.table} description={objects} />, sort: (r) => r.table },
    { key: "mode", label: t("Read"), render: (r) => (r.mode === "change_date" ? t("Changed records") : t("In full")) },
    { key: "read", label: t("Rows read"), align: "end", render: (r) => num(r.rows_read), sort: (r) => r.rows_read },
    { key: "total", label: t("Rows in table"), align: "end", render: (r) => num(r.rows_total) },
    { key: "ins", label: t("New"), align: "end", render: (r) => num(r.inserted) },
    { key: "upd", label: t("Changed"), align: "end", render: (r) => num(r.updated) },
    { key: "del", label: t("Removed"), align: "end", render: (r) => num(r.deleted) },
    { key: "same", label: t("Unchanged"), align: "end", render: (r) => num(r.unchanged) },
  ];
  const sub = !c ? t("Tables this run read.") : c.delta ? (c.delta.since ? t("Changes only, since {when}.", { when: sinceText(c.delta.since) }) : t("Changes only.")) : t("Full pull: every record was read.");
  return (
    <Card title={t("What changed")} sub={sub}>
      {q.isLoading ? <Skeleton lines={3} label={t("Loading what changed")} />
        : q.isError ? <ErrorState heading={t("What changed could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : !c?.tables.length ? <EmptyState heading={t("No tables recorded")} body={t("This run kept no per-table record of what it read.")} />
        : (
          <>
            <dl className="mx-tiles">
              <StatTile label={t("Rows read")} value={formatInt(c.totals.rows_read)} note={t("Of {n} in the tables", { n: formatInt(c.totals.rows_total) })} />
              <StatTile label={t("New")} value={c.totals.inserted == null ? t("n/a") : formatInt(c.totals.inserted)} />
              <StatTile label={t("Changed")} value={c.totals.updated == null ? t("n/a") : formatInt(c.totals.updated)} />
              <StatTile label={t("Removed")} value={c.totals.deleted == null ? t("n/a") : formatInt(c.totals.deleted)} />
            </dl>
            <DataTable columns={cols} rows={c.tables} rowKey={(r) => r.table} label={t("What changed")} height={240} />
          </>
        )}
    </Card>
  );
}

function useChanges(id: string) {
  return useQuery({ queryKey: ["next", "run", id, "changes", useFixture()], queryFn: () => getVersionChanges(id) });
}

function Trend({ systemId }: { systemId: string }) {
  const q = useQuery({ queryKey: ["next", "run", "trend", systemId, useFixture()], queryFn: () => getRuleTrend(systemId, 8), enabled: !!systemId });
  const points = useMemo(() => {
    const d = q.data;
    if (!d) return [];
    return d.runs.map((r, i) => {
      const sum = d.rules.reduce((a, x) => a + (x.failing[i] ?? 0), 0);
      return { axis: r.run_number != null ? `#${r.run_number}` : "", title: r.run_at ? when(r.run_at) : "", value: sum };
    });
  }, [q.data]);
  const top = useMemo(() => {
    const d = q.data;
    if (!d) return [];
    const last = d.runs.length - 1;
    return [...d.rules].map((r) => ({ ...r, now: r.failing[last] ?? 0 })).sort((a, b) => b.now - a.now).slice(0, 5);
  }, [q.data]);
  return (
    <Card title={t("Failing records over the last runs")} sub={t("Added up across every rule of this system.")}>
      <TrendArea points={points} label={t("Failing records per run")} emptyLabel={t("No earlier runs to trend yet.")}
        state={q.isLoading ? "loading" : q.isError ? "error" : undefined} errorText={t("The trend could not be loaded.")} onRetry={() => void q.refetch()} />
      {top.length ? <div className="mx-links">{top.map((r) => <span key={r.check_id}><FieldChip code={r.check_id} description={moduleText(r.module)} /> <span className="rn-num">{r.now}</span></span>)}</div> : null}
    </Card>
  );
}

function Predict({ systemId, modules }: { systemId: string; modules: string[] }) {
  const q = useQuery({ queryKey: ["next", "run", "predict", systemId, modules.join(","), useFixture()], queryFn: () => getRunPrediction({ system_id: systemId || undefined, modules }) });
  const p = q.data;
  return (
    <Card title={t("What the next run will take")} sub={t("From how earlier runs of these objects went.")}>
      {q.isLoading ? <Skeleton lines={3} label={t("Loading the estimate")} /> : !p || !p.objects.length ? <EmptyState heading={t("No estimate yet")} body={t("Run these objects a few times to get one.")} /> : (
        <>
          <dl className="mx-tiles">
            <StatTile label={t("Expected time")} value={secs(p.total.seconds)} note={t("Between {low} and {high}", { low: secs(p.total.seconds_low), high: secs(p.total.seconds_high) })} />
            <StatTile label={t("Records")} value={p.total.records == null ? t("n/a") : formatInt(p.total.records)} note={t("Records the next run will read")} />
            <StatTile label={t("Jobs ahead")} value={p.queue.waiting} note={t("Jobs queued before this one")} />
          </dl>
          <div className="mx-links">{p.objects.map((o) => <span key={o.module}><FieldChip code={o.module} description={moduleText(o.module)} /> <span className="rn-num">{secs(o.seconds)}</span></span>)}</div>
        </>
      )}
    </Card>
  );
}

function Activity({ id, status, at }: { id: string; status: string; at: string | null }) {
  const [events, setEvents] = useState<RunEvent[]>([]);
  useEffect(() => streamRunEvents(id, (e) => setEvents((x) => [...x.slice(-49), e]), () => undefined), [id]);
  return (
    <Card title={t("Activity")} sub={t("Live while the run works.")}>
      {events.length === 0 ? (isLive(status)
        ? <EmptyState heading={t("Waiting for events")} body={t("Events show here as the run works.")} />
        : <EmptyState heading={t("The run has finished")} body={t("{status}, {when}. Live events show only while a run works; the steps above record what it did.", { status: statusLabel(status), when: when(at) })} />) : (
        <ul className="rn-list">{events.map((e, i) => <li key={i}><code className="mx-code">{e.type}</code> {typeof e.data === "string" ? e.data : ""}</li>)}</ul>
      )}
    </Card>
  );
}

function ProfileTab({ id, systemId, modules }: { id: string; systemId: string; modules: string[] }) {
  const fx = useFixture();
  const toast = useToast();
  const qc = useQueryClient();
  const [obj, setObj] = useState(modules[0] ?? "");
  const profile = useQuery({ queryKey: ["next", "run", id, "profile", obj, systemId, fx], queryFn: () => getProfile(id, obj, systemId || undefined), enabled: !!obj });
  const sem = useQuery({ queryKey: ["next", "run", id, "sem", fx], queryFn: () => getSemanticTypes(id) });
  const set = async (c: SemanticColumn, v: string) => {
    try { await putSemanticType(id, c.column, v as SemanticType | "none"); qc.invalidateQueries({ queryKey: ["next", "run", id, "sem"] }); toast(t("Column type saved"), "good"); }
    catch (e) { toast(baselineRefusalOf(e)?.detail ?? t("That did not work. Nothing was changed."), "bad"); }
  };
  const save = (format: string) => exportVersionProfile(systemId, id, obj, format as "csv" | "xlsx");
  const tables = profile.data?.tables ?? [];
  const tcols: Column<(typeof tables)[number]>[] = [
    { key: "table", label: t("Table"), render: (x) => <FieldChip code={x.table} description={moduleText(obj)} /> },
    { key: "rows", label: t("Rows profiled"), align: "end", render: (x) => <span className="rn-num">{formatInt(x.rows)}</span> },
    { key: "all", label: t("Rows in table"), align: "end", render: (x) => <span className="rn-num">{formatInt(x.table_rows)}</span> },
    { key: "fields", label: t("Fields"), align: "end", render: (x) => <span className="rn-num">{x.fields.length}</span> },
  ];
  const opts = [{ value: "none", label: t("No type") }, ...SEM.map((s) => ({ value: s, label: s }))];
  const scols: Column<SemanticColumn>[] = [
    { key: "col", label: t("Column"), render: (c) => <FieldChip code={c.column} description={c.detected ? t("Looks like {type}", { type: c.detected }) : t("No type detected")} /> },
    { key: "conf", label: t("Confidence"), align: "end", render: (c) => <span className="rn-num">{c.confidence == null ? t("n/a") : `${Math.round(c.confidence * 100)}%`}</span> },
    { key: "conform", label: t("Conforming"), align: "end", render: (c) => <span className="rn-num">{c.conformance == null ? t("n/a") : `${Math.round(c.conformance * 100)}%`}</span> },
    { key: "type", label: t("Type"), render: (c) => <Select aria-label={t("Type of {column}", { column: c.column })} value={c.type ?? "none"} options={opts} onChange={(e) => set(c, e.target.value)} /> },
  ];
  return (
    <div className="mx-col">
      <Card title={t("Profile")} sub={t("What each table of the object holds.")}
        action={<span className="rn-row-actions"><ExportMenu label={t("Export profile")} formats={[{ id: "xlsx", label: t("Excel workbook") }, { id: "csv", label: t("CSV") }]} onExport={save} /></span>}>
        <Field label={t("Object")}><Select value={obj} onChange={(e) => setObj(e.target.value)} options={modules.map((m) => ({ value: m, label: moduleText(m) }))} /></Field>
        {profile.isLoading ? <Skeleton lines={4} label={t("Loading the profile")} /> : tables.length === 0 ? <EmptyState heading={t("No profile for this object")} body={t("The run did not profile it.")} /> : (
          <DataTable columns={tcols} rows={tables} rowKey={(x) => x.table} label={t("Profiled tables")} height={240} />
        )}
      </Card>
      {profile.data ? <MinedDependencies object={obj} deps={profile.data.dependencies} onDone={() => void profile.refetch()} /> : null}
      <Card title={t("Column types")} sub={t("Confirm what each column holds so its values are checked.")}>
        {sem.isLoading ? <Skeleton lines={4} label={t("Loading the column types")} /> : !sem.data?.columns.length ? <EmptyState heading={t("No columns profiled")} body={t("Column types appear once the run is profiled.")} /> : (
          <DataTable columns={scols} rows={sem.data.columns} rowKey={(c) => c.column} label={t("Column types")} height={320} />
        )}
      </Card>
    </div>
  );
}

function ConfigTab({ id }: { id: string }) {
  const q = useQuery({ queryKey: ["next", "run", id, "config", useFixture()], queryFn: () => getConfigMatches(id) });
  const [cause, setCause] = useState<{ id: string; module: string } | null>(null);
  if (q.isLoading) return <Skeleton lines={5} label={t("Loading the configuration matches")} />;
  const items = q.data?.items ?? [];
  if (!items.length) return <EmptyState heading={t("No configuration matches")} body={t("No failing record of this run traces to configuration.")} />;
  const cols: Column<(typeof items)[number]>[] = [
    { key: "cls", label: t("Verdict"), render: (m) => classText(m.classification) },
    { key: "rule", label: t("Rule"), render: (m) => <FieldChip code={m.check_id} description={moduleText(m.module)} /> },
    { key: "field", label: t("Field"), render: (m) => (m.field ? <FieldChip code={m.field} description={m.std_rule_expectation ?? ""} /> : "") },
    { key: "val", label: t("Value found"), render: (m) => m.actual_value ?? "" },
    { key: "evid", label: t("Configuration evidence"), render: (m) => m.config_evidence ?? "" },
    { key: "act", label: t("What to do"), render: (m) => m.recommended_action ?? "" },
  ];
  return (
    <div className="mx-col">
      <Card title={t("What the run's failures trace to")}><MatchSummary id={id} /></Card>
      <Card title={t("Configuration matches")} sub={t("{n, plural, one {# record} other {# records}}", { n: q.data?.total ?? items.length })}
        action={<ExportMenu label={t("Export configuration matches")} formats={[{ id: "xlsx", label: t("Excel workbook") }]} onExport={() => downloadConfigMatches(id)} />}>
        <DataTable columns={cols} rows={items} rowKey={(m) => `${m.check_id}/${m.record_key}/${m.field}`} label={t("Configuration matches")} height={400} onSelect={(m) => setCause({ id: m.check_id, module: m.module })} />
      </Card>
      <RootCauseSheet checkId={cause?.id ?? null} module={cause?.module} onClose={() => setCause(null)} />
    </div>
  );
}

export function Run({ id }: { id: string }) {
  useInterfaceLang();
  const fx = useFixture();
  const crumbs = useCrumbs();
  const href = (p: string) => withFixture(p, fx);
  const router = useRouter();
  const params = useSearchParams();
  const sheet = useSheet();
  const toast = useToast();
  const qc = useQueryClient();
  const run = useRun(id);
  const changes = useChanges(id);
  const [tab, setTab] = useUrlParam<Tab>("tab", "overview", TABS);
  const [dlg, setDlg] = useState<"rename" | "delete" | "archive" | "restore" | null>(null);
  const [text, setText] = useState("");
  const manifest = useQuery({ queryKey: ["v2", "manifest", id, fx], queryFn: () => getSnapshotManifest(id), retry: false });
  const purged = manifest.data?.purged === true;
  const h = run.data;
  const modules = h ? modulesOf(h) : [];
  const systemId = h?.metadata?.system_id ?? "";
  const focus = modules[0] ?? "";
  // The last five other runs of this system, oldest first, then this run: the multi-run compare link.
  const recent = useRunsPage({ system_id: systemId, limit: 6 }, !!systemId);
  const cmp = [...(recent.data?.versions ?? []).map((v) => v.id).filter((x) => x !== id).slice(0, 5).reverse(), id];
  const groups = useWorkGroups(focus, id, !!focus);
  const proposals = (groups.data ?? []).reduce((n, g) => n + Math.min(g.proposed, g.open), 0);
  const chat = useAletheia();
  // Score by run, oldest to newest, for the runs of this system that carry a score: the waterfall of what each run changed.
  const series = [...(recent.data?.versions ?? [])].sort((a, b) => String(a.run_at).localeCompare(String(b.run_at))).map((v) => ({ v, score: runScore(v) })).filter((x): x is { v: typeof x.v; score: number } => x.score !== null);
  const opened = params.get("open") === "extract-target";
  useEffect(() => { if (opened && h) sheet.open("extract-target", { run: id }); }, [opened, h, id]); // eslint-disable-line react-hooks/exhaustive-deps

  useAletheiaScope({
    key: `run:${id}`,
    label: h ? t("Asking about {run}", { run: runTitle(h) }) : t("Asking about this run"),
    suggestions: [t("How did this run score?"), t("What should I do next?")],
    answer: (prompt) => {
      if (!h) return answer(t("The run has not loaded yet."), []);
      if (prompt === t("How did this run score?")) {
        return answer(t("{run} scored {score}.", { run: runTitle(h), score: scoreText(runScore(h)) }), Object.entries(h.dqs_summary ?? {}).map(([m, s]) => `${m}: ${scoreText(s.composite_score ?? s.raw_score ?? null)}`));
      }
      return answer(t("Compare it with an earlier run to see what changed."), [], [{ id: "cmp", label: t("Compare with another run"), onClick: () => sheet.open("compare", { run: id }) }]);
    },
  });

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    try { await fn(); toast(ok, "good"); qc.invalidateQueries({ queryKey: ["next"] }); }
    catch (e) {
      const r = baselineRefusalOf(e);
      const blocked = (e as { response?: { data?: { detail?: { blocked_reason?: string } } } })?.response?.data?.detail?.blocked_reason;
      toast(r?.detail ?? blocked ?? t("That did not work. Nothing was changed."), "bad");
    }
  };
  const close = () => { setDlg(null); setText(""); };

  if (run.isLoading) return <div className="mx-col"><JobHairline only={id} /><Skeleton lines={8} label={t("Loading the run")} /></div>;
  if (run.isError || !h) return <div className="mx-col"><PageHeader crumbs={crumbs("runs", t("Run {run}", { run: id }))} title={t("Run {run}", { run: id })} /><ErrorState heading={t("The run could not be loaded")} retryLabel={t("Try again")} onRetry={() => run.refetch()} /></div>;
  const label = h.label || h.id;

  return (
    <div className="mx-col">
      <JobHairline only={id} />
      <PageHeader variant="stage" crumbs={crumbs("runs", runTitle(h))} title={runTitle(h)} context={`${sourceLabel(h)}, ${when(h.run_at)}`}
        visual={series.length > 1
          ? <ScoreWaterfall label={t("Score by run, what each run changed")} start={series[0].score} startLabel={runTitle(series[0].v)} endLabel={t("Now")}
            steps={series.slice(1).map((x, i) => ({ label: runTitle(x.v), delta: x.score - series[i].score }))} />
          : undefined}
        stepper={focus ? <Cycle id={id} module={focus} status={h.status} /> : undefined}
        actions={
          <span className="rn-row-actions">
            <Button variant="secondary" onClick={() => sheet.open("compare", { run: id })}>{t("Compare")}</Button>
            {cmp.length > 2 ? <span data-testid="run-compare"><Button variant="secondary" href={href(`/run/${cmp[0]}/vs/${id}?runs=${cmp.join(",")}`)}>{t("Compare with the last {n} runs", { n: cmp.length - 1 })}</Button></span> : null}
            <Button variant="secondary" onClick={() => router.push(href(`${runPath(id)}/agreement`))}>{t("Agreement")}</Button>
            <Button variant={proposals > 0 ? "secondary" : "primary"} size={proposals > 0 ? undefined : "xl"} onClick={() => sheet.open("upload", { run: id, module: focus })}>{t("Upload cleaned file")}</Button>
            {proposals > 0 ? <Button variant="primary" size="xl" href={href(`/work?module=${encodeURIComponent(focus)}&seg=proposed`)} title={t("Review the fixes Aletheia proposes for this run")}>{t("Open {n} proposals", { n: proposals })}</Button> : null}
          </span>
        } />
      <AletheiaInline variant="strip" title={t("Aletheia readout")} scope={t("Scoped to {run}", { run: runTitle(h) })} question={null} empty={t("There is nothing to explain yet. Run a score first.")} evidenceLabel={t("Evidence")}
        answer={[t("{run} scored {score}.", { run: runTitle(h), score: scoreText(runScore(h)) }), ...(series.length > 1 ? [t("Over the last {n} runs the score moved from {a} to {b}.", { n: series.length, a: scoreText(series[0].score), b: scoreText(series[series.length - 1].score) })] : [])]}
        evidence={Object.entries(h.dqs_summary ?? {}).map(([m, sc]) => ({ id: m, label: `${moduleText(m)} ${scoreText(sc.composite_score ?? sc.raw_score ?? null)}` }))}
        actions={[{ id: "cmp", label: t("Compare with another run"), onClick: () => sheet.open("compare", { run: id }), title: t("Pick a second run and see what changed") }, { id: "chat", label: t("Ask Aletheia more"), onClick: () => chat.setOpen(true), title: t("Open the chat scoped to this run") }]}
        askLabel={t("Ask about this run")} askPlaceholder={t("Ask about this run")} askButton={t("Ask")} onAsk={(q) => void chat.ask(q)} />
      <dl className="mx-tiles">
        <StatTile label={t("Score")} value={scoreText(runScore(h))} note={t("Data quality score for this run")} />
        <StatTile label={t("Status")} value={<StatusPill s={h.status} />} note={t("Where this run is now")} />
        <StatTile label={t("Baseline")} value={h.metadata?.baseline ? t("Yes") : t("No")} note={t("Whether later runs compare to this one")} />
        <StatTile label={t("Objects")} value={modules.length} note={t("Objects checked in this run")} />
        <StatTile label={t("Pull")} value={pullModeText(changes.data)} note={changes.data?.delta?.since ? t("Since {when}", { when: sinceText(changes.data.delta.since) }) : t("How the data was read")} />
      </dl>
      <CarryStats id={id} />
      <Modules list={modules} />
      <Tabs idBase="run-tab" label={t("Run sections")} value={tab} onChange={(v) => setTab(v as Tab)}
        items={[{ id: "overview", label: t("Overview") }, { id: "profile", label: t("Profile") }, { id: "config", label: t("Configuration") }]} />
      <div role="tabpanel" id={`run-tab-panel-${tab}`} aria-labelledby={`run-tab-tab-${tab}`} className="mx-col">
        {tab === "overview" ? (
          <>
            <SplitCapped systemId={systemId} versionId={id} capped={cappedReads(h.metadata)} />
            <Card title={t("What you can do")} sub={t("Actions on this run.")}>
              <div className="mx-links">
                <Button variant="secondary" onClick={() => act(() => analyseRun(id), t("Analysis started"))}>{t("Analyse again")}</Button>
                <Button variant="secondary" onClick={() => act(() => pinBaseline(id, !h.metadata?.baseline), h.metadata?.baseline ? t("Baseline removed") : t("Set as baseline"))}>{h.metadata?.baseline ? t("Remove baseline") : t("Set as baseline")}</Button>
                <Button variant="secondary" onClick={() => act(() => rerunAgents(id), t("Agents started"))}>{t("Run the agents")}</Button>
                <Button variant="secondary" onClick={() => { setText(h.label ?? ""); setDlg("rename"); }}>{t("Rename")}</Button>
                <ExportMenu label={t("Download the run report")} formats={[{ id: "pdf", label: t("PDF report") }]} onExport={() => downloadRunReport(id)} />
                <ExportMenu label={t("Download reconciliation")} formats={[{ id: "xlsx", label: t("Excel workbook") }]} onExport={() => downloadReconciliation(id, { top: 10 })} />
                <Button variant="secondary" onClick={() => sheet.open("extract-target", { run: id })}>{t("Extract target files")}</Button>
                <Button variant="secondary" onClick={() => setDlg("archive")}>{t("Archive older runs")}</Button>
                <Button variant="secondary" onClick={() => setDlg("restore")}>{t("Restore archived runs")}</Button>
                <ActionMenu label={t("More actions")} items={[{ id: "replay", label: t("Replay this run"), disabled: purged, title: purged ? t("The data of this run was purged, so it cannot be replayed.") : t("Run the rules again on the stored data of this run"), onClick: () => sheet.open("run-replay", { run: id }) }, { id: "del", label: t("Delete this run"), danger: true, onClick: () => { setText(""); setDlg("delete"); } }]} />
              </div>
            </Card>
            <Changes q={changes} modules={modules} />
            <Steps id={id} status={h.status} />
            <div className="mx-split">
              {systemId ? <Trend systemId={systemId} /> : null}
              <Predict systemId={systemId} modules={modules} />
            </div>
            <Activity id={id} status={h.status} at={h.run_at ?? null} />
            <Replays id={id} />
          </>
        ) : tab === "profile" ? <ProfileTab id={id} systemId={systemId} modules={modules} /> : <ConfigTab id={id} />}
      </div>
      <Confirm open={dlg === "rename"} title={t("Rename this run")} confirmLabel={t("Save")} cancelLabel={t("Cancel")} onCancel={close}
        onConfirm={() => { const v = text.trim(); close(); void act(() => renameRun(id, v), t("Run renamed")); }}>
        <Field label={t("Name")}><Input value={text} onChange={(e) => setText(e.target.value)} /></Field>
      </Confirm>
      <Confirm open={dlg === "archive"} title={t("Archive older runs?")} confirmLabel={t("Archive")} cancelLabel={t("Cancel")} onCancel={close}
        onConfirm={() => { close(); void act(() => archiveRuns(10), t("Older runs archived")); }}>{t("The latest 10 runs stay. Every older run is archived. The baseline run is kept.")}</Confirm>
      <Confirm open={dlg === "restore"} title={t("Restore archived runs?")} confirmLabel={t("Restore")} cancelLabel={t("Cancel")} onCancel={close}
        onConfirm={() => { close(); void act(() => restoreRuns(), t("Archived runs restored")); }}>{t("Every archived run comes back into the list.")}</Confirm>
      <Confirm danger open={dlg === "delete"} title={t("Delete this run for good?")} confirmLabel={t("Delete")} cancelLabel={t("Cancel")} onCancel={close}
        onConfirm={() => { const v = text; close(); void act(async () => { await purgeVersion(id, v); router.push(href("/runs")); }, t("Run deleted")); }}>
        <p>{t("Only an archived run can be deleted. Type its name to confirm: {name}", { name: label })}</p>
        <Field label={t("Name")}><Input value={text} onChange={(e) => setText(e.target.value)} /></Field>
      </Confirm>
    </div>
  );
}
