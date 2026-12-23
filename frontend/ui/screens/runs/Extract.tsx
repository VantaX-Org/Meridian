"use client";

import { ChangedRecordsLine } from "@/ui/screens/people/ContractRecords";
import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { createRunSchedule, pauseRunSchedule, resumeRunSchedule, type RunSchedule } from "@/lib/api/v2/admin";
import { cancelJob } from "@/lib/api/v2/run-ops";
import { getJobsList, resumeExtraction, retryJobById } from "@/lib/api/v2/runs";
import { getTriggerModules, triggerModules, type ModuleStatus } from "@/lib/api/v2/syncTrigger";
import { useLiveRuns, type LivePart, type RunProgress } from "@/lib/api/next/live-runs";
import { useRunSchedules } from "@/lib/v2/admin-queries";
import { describeCron } from "@/lib/v2/cron";
import { useSystemsExtended } from "@/lib/v2/runs-queries";
import { useV2Session } from "@/lib/v2/hooks";
import { moduleText } from "@/lib/v2/labels";
import { rowsText } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import type { Job } from "@/types/jobs";
import { Badge, Button, Card, Confirm, DataTable, EmptyState, ErrorState, FieldChip, Select, Skeleton, useToast, type Column } from "@/ui/kit";
import { PullProgress } from "@/ui/kit/DStates";
import { statusLabel, statusTone, when } from "./util";
import { useCan } from "@/ui/screens/admin/common";
import { PullMode, usePullMode } from "./PullMode";
import { StoredData } from "./StoredData";

/** Sundays at 22:00 UTC, the weekly pull the spec asks for. */
export const SUNDAY_NIGHT = "0 22 * * 0";
const ACTIVE = new Set(["queued", "running"]);
const pulls = (runs: RunProgress[]) => runs.filter((r) => r.kind === "extraction" && ACTIVE.has(r.status));
export const cause = (e: unknown): string => (e instanceof Error && e.message ? e.message : t("The server did not answer."));

/** The pull in flight: rows so far, one line per object, and the one action that stops it. */
function ActivePulls() {
  const toast = useToast();
  const live = useLiveRuns();
  const me = useV2Session();
  const [stop, setStop] = useState<RunProgress | null>(null);
  const active = pulls(live.runs);
  const parts = active.flatMap((r) => r.parts);
  const columns: Column<LivePart>[] = [
    { key: "name", label: t("Object"), render: (p) => <FieldChip code={p.name} description={moduleText(p.name)} /> },
    { key: "state", label: t("State"), render: (p) => <Badge tone={p.state === "failed" ? "stop" : p.state === "done" ? "go" : p.state === "running" ? "info" : "neutral"}>{statusLabel(p.state)}</Badge> },
    { key: "rows", label: t("Rows"), align: "end", sort: (p) => p.done, render: (p) => <span className="rn-num">{p.state === "queued" ? t("n/a") : rowsText(p.done, p.total)}</span> },
  ];
  const doStop = async () => {
    const r = stop;
    setStop(null);
    if (!r) return;
    try { await cancelJob(r.id); toast(t("Pull stopped."), "good"); void live.refetch(); } catch (e) { toast(cause(e), "bad"); }
  };
  if (live.isLoading) return <Skeleton lines={3} label={t("Loading the live pulls")} />;
  if (live.isError) return <ErrorState heading={t("The live pulls could not be loaded")} body={t("The progress service did not answer. Try again in a moment.")} retryLabel={t("Try again")} onRetry={() => void live.refetch()} />;
  if (!active.length) return <EmptyState heading={t("No pull is running")} body={t("Start a run to pull from SAP. Progress shows here while it works.")} />;
  return (
    <>
      {active.map((r) => (
        <PullProgress key={r.id} object={r.modules.map(moduleText).join(", ") || r.label} done={r.rows} total={r.step.unit === "rows" && r.step.total ? Math.max(r.rows, r.step.total) : null} onStop={me.can("trigger_sync") || me.can("manage_systems") ? () => setStop(r) : () => toast(t("You need the trigger sync permission to stop a pull."), "info")} />
      ))}
      {parts.length ? <Card title={t("Rows per object")} sub={t("Counts update while the pull runs.")}><DataTable id="extract-parts" columns={columns} rows={parts} rowKey={(p) => p.name} label={t("Rows per object")} /></Card> : null}
      <Confirm open={!!stop} title={t("Stop the pull?")} confirmLabel={t("Stop the pull")} cancelLabel={t("Keep pulling")} danger onConfirm={() => void doStop()} onCancel={() => setStop(null)}>
        {t("Rows already pulled are kept. You can start the pull again later.")}
      </Confirm>
    </>
  );
}

/** Re-check objects from the rows already stored. */
function Objects() {
  const fx = useFixture();
  const toast = useToast();
  const qc = useQueryClient();
  const run = useV2Session().can("trigger_sync");
  const q = useQuery({ queryKey: ["v2", "sync-trigger", fx] as const, queryFn: getTriggerModules });
  const go = async (m: ModuleStatus) => {
    try {
      const r = await triggerModules([m.module_id]);
      toast(r.skipped.length ? t("{object} has no stored pull yet. Pull it first.", { object: moduleText(m.module_id) }) : t("{object} is being checked again.", { object: moduleText(m.module_id) }), r.skipped.length ? "info" : "good");
      void qc.invalidateQueries({ queryKey: ["v2", "sync-trigger"] });
    } catch (e) { toast(cause(e), "bad"); }
  };
  const columns: Column<ModuleStatus>[] = [
    { key: "o", label: t("Object"), sort: (m) => m.module_id, render: (m) => <FieldChip code={m.module_id} description={m.label || moduleText(m.module_id)} /> },
    { key: "s", label: t("Status"), render: (m) => <Badge tone={statusTone(m.status)}>{statusLabel(m.status)}</Badge> },
    { key: "l", label: t("Last pull"), sort: (m) => m.last_run_at ?? "", render: (m) => when(m.last_run_at) },
    { key: "a", label: "", align: "end", render: (m) => <Button variant="ghost" disabled={!run || m.status === "running"} title={!run ? t("Your role cannot start a run.") : m.status === "running" ? t("This object is being checked now.") : undefined} onClick={() => void go(m)}>{t("Check again")}</Button> },
  ];
  if (q.isLoading) return <Skeleton lines={4} label={t("Loading the objects")} />;
  if (q.isError) return <ErrorState heading={t("The objects could not be loaded")} body={t("The object list did not answer. Try again in a moment.")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const rows = q.data ?? [];
  if (!rows.length) return <EmptyState heading={t("No object is licensed")} body={t("Ask an administrator to license an object, then pull it here.")} />;
  return <Card title={t("Objects")} sub={t("Check an object again from the rows already pulled.")}><DataTable id="extract-objects" columns={columns} rows={rows} rowKey={(m) => m.module_id} label={t("Objects")} height={320} /></Card>;
}

/** The weekly pull: list, pause, resume, and one click to set Sundays 22:00. */
function Schedules() {
  const toast = useToast();
  const qc = useQueryClient();
  const manage = useV2Session().can("manage_systems");
  const sched = useRunSchedules();
  const systems = useSystemsExtended();
  const fx = useFixture();
  const mods = useQuery({ queryKey: ["v2", "sync-trigger", fx] as const, queryFn: getTriggerModules });
  const [sys, setSys] = useState("");
  const [mod, setMod] = useState("");
  const pull = usePullMode(sys, mod ? [mod] : []);
  const list = sched.data?.schedules ?? [];
  const refresh = () => qc.invalidateQueries({ queryKey: ["v2", "admin"] });
  const toggle = async (s: RunSchedule) => {
    try { await (s.active ? pauseRunSchedule(s.id) : resumeRunSchedule(s.id)); toast(s.active ? t("Schedule paused.") : t("Schedule resumed."), "good"); void refresh(); } catch (e) { toast(cause(e), "bad"); }
  };
  const create = async () => {
    try { await createRunSchedule({ system_id: sys, modules: [mod], cron: SUNDAY_NIGHT, extraction_mode: pull.delta ? "delta" : "full", active: true }); toast(t("Scheduled for Sundays at 22:00."), "good"); void refresh(); } catch (e) { toast(cause(e), "bad"); }
  };
  const columns: Column<RunSchedule>[] = useMemo(() => [
    { key: "n", label: t("System"), render: (s) => s.system_name },
    { key: "m", label: t("Objects"), render: (s) => <span className="rn-chips">{s.modules.map((m) => <FieldChip key={m} code={m} description={moduleText(m)} />)}</span> },
    { key: "c", label: t("When"), render: (s) => describeCron(s.schedule_cron ?? s.cadence.cron) },
    { key: "x", label: t("Next run"), sort: (s) => s.next_run_at ?? "", render: (s) => when(s.next_run_at) },
    { key: "a", label: "", align: "end", render: (s) => <Button variant="ghost" disabled={!manage} title={manage ? undefined : t("Your role cannot manage system settings.")} onClick={() => void toggle(s)}>{s.active ? t("Pause") : t("Resume")}</Button> },
  // eslint-disable-next-line react-hooks/exhaustive-deps
  ], [manage]);
  if (sched.isLoading) return <Skeleton lines={3} label={t("Loading the schedules")} />;
  if (sched.isError) return <ErrorState heading={t("The schedules could not be loaded")} body={t("The schedule service did not answer. Try again in a moment.")} retryLabel={t("Try again")} onRetry={() => void sched.refetch()} />;
  const sysOpts = [{ value: "", label: t("Pick a system") }, ...(systems.data ?? []).map((s) => ({ value: s.id, label: s.name }))];
  const modOpts = [{ value: "", label: t("Pick an object") }, ...(mods.data ?? []).map((m) => ({ value: m.module_id, label: m.label || moduleText(m.module_id) }))];
  return (
    <Card title={t("Schedule")} sub={t("A weekly pull keeps every run fresh without anyone starting it.")}>
      {list.length ? <DataTable id="extract-schedules" columns={columns} rows={list} rowKey={(s) => s.id} label={t("Schedule")} /> : <EmptyState heading={t("Nothing is scheduled")} body={t("Pick a system and an object to pull every Sunday at 22:00.")} />}
      {manage ? (
        <div className="rn-filters">
          <Select aria-label={t("System")} value={sys} onChange={(e) => setSys(e.target.value)} options={sysOpts} />
          <Select aria-label={t("Object")} value={mod} onChange={(e) => setMod(e.target.value)} options={modOpts} />
          <Button disabled={!sys || !mod} title={!sys ? t("Choose a system first.") : !mod ? t("Choose an object first.") : t("Add the weekly pull with the pull chosen below.")} onClick={() => void create()}>{t("Pull every Sunday at 22:00")}</Button>
        </div>
      ) : null}
      {manage && sys && mod ? <PullMode pull={pull} compact /> : null}
    </Card>
  );
}

/** Every pull so far, with retry for a failed one and a confirmed stop for a live one. */
function History() {
  const fx = useFixture();
  const can = useCan();
  const toast = useToast();
  const qc = useQueryClient();
  const [stop, setStop] = useState<Job | null>(null);
  const [again, setAgain] = useState<Job | null>(null);
  const q = useQuery({ queryKey: ["next", "runs", "jobs", fx], queryFn: () => getJobsList(100), refetchInterval: 15_000 });
  const done = async (j: Job, kind: "retry" | "resume" | "cancel") => {
    setStop(null); setAgain(null);
    try {
      await (kind === "retry" ? retryJobById(j.id) : kind === "resume" ? resumeExtraction(j.system_id ?? "", j.id) : cancelJob(j.id));
      toast(kind === "retry" ? t("Pull started again.") : kind === "resume" ? t("Pull resumed. Stored tables are not read again.") : t("Pull stopped."), "good"); void qc.invalidateQueries({ queryKey: ["next", "runs", "jobs"] }); } catch (e) { toast(cause(e), "bad"); }
  };
  const list = (q.data ?? []).filter((j) => j.kind === "extraction");
  const columns: Column<Job>[] = [
    { key: "l", label: t("Pull"), render: (j) => j.label },
    { key: "s", label: t("Status"), render: (j) => <span className="mx-row-acts"><Badge tone={statusTone(j.status)}>{statusLabel(j.status)}</Badge>{ACTIVE.has(j.status) ? <span className="mx-muted" data-testid="pull-progress">{j.rows_total > 0 ? rowsText(j.rows_done, j.rows_total) : `${Math.round(j.percent ?? 0)}%`}</span> : null}</span> },
    { key: "t", label: t("Started"), sort: (j) => j.started_at ?? 0, render: (j) => when(j.started_at ? j.started_at * 1000 : null) },
    { key: "a", label: "", align: "end", render: (j) => (
      <span className="mx-row-acts">
        {j.status === "failed" || j.status === "cancelled" ? (() => {
          const tables = Object.keys(j.checkpoint ?? {}).length;
          const why = !can("analyse") ? t("Your role cannot resume a pull.") : !j.system_id ? t("This pull has no system to resume against.") : !tables ? t("Nothing was stored before it failed, so there is nothing to resume. Use Retry.") : t("Run the pull again and skip the {n, plural, one {# table} other {# tables}} it already stored", { n: tables });
          const ok = can("analyse") && !!j.system_id && tables > 0;
          return <span title={why}><Button variant="ghost" disabled={!ok} onClick={() => setAgain(j)}>{t("Resume")}</Button></span>;
        })() : null}
        {j.status === "failed" || j.status === "cancelled" ? <Button variant="ghost" onClick={() => void done(j, "retry")}>{t("Retry")}</Button> : null}
        {ACTIVE.has(j.status) ? <Button variant="ghost" onClick={() => setStop(j)}>{t("Cancel")}</Button> : null}
      </span>
    ) },
  ];
  if (q.isLoading) return <Skeleton lines={4} label={t("Loading the pulls")} />;
  if (q.isError) return <ErrorState heading={t("The pulls could not be loaded")} body={t("The job list did not answer. Try again in a moment.")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  if (!list.length) return <EmptyState heading={t("No pull yet")} body={t("Start a run to pull from SAP. Each pull shows here.")} />;
  return (
    <Card title={t("Pull history")} sub={t("{n, plural, one {# pull} other {# pulls}}", { n: list.length })}>
      <DataTable id="extract-history" viewMenu columns={columns} rows={list} rowKey={(j) => j.id} label={t("Pull history")} height={360} />
      <Confirm open={!!again} title={t("Resume this pull?")} confirmLabel={t("Resume the pull")} cancelLabel={t("Keep it")} onConfirm={() => again && void done(again, "resume")} onCancel={() => setAgain(null)}>
        {t("Tables already stored are not read again. The pull continues with the rest.")}
      </Confirm>
      <Confirm open={!!stop} title={t("Cancel this pull?")} confirmLabel={t("Cancel the pull")} cancelLabel={t("Keep it")} danger onConfirm={() => stop && void done(stop, "cancel")} onCancel={() => setStop(null)}>
        {t("Rows already pulled are kept.")}
      </Confirm>
    </Card>
  );
}

/** The stored data of the newest finished pull that has a run. Empty and error states are the card's own. */
function Latest() {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["next", "runs", "jobs", fx], queryFn: () => getJobsList(100), refetchInterval: 15_000 });
  const job = (q.data ?? []).filter((j) => j.kind === "extraction" && j.status === "completed" && j.version_id).sort((a, b) => (b.finished_at ?? 0) - (a.finished_at ?? 0))[0];
  if (q.isLoading) return <Skeleton lines={3} label={t("Loading the stored data")} />;
  if (q.isError) return <ErrorState heading={t("The stored data could not be read")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  if (!job?.version_id) return <Card title={t("Stored data")}><EmptyState heading={t("No stored data yet")} body={t("Finish a pull and its stored data shows here.")} /></Card>;
  return <StoredData versionId={job.version_id} />;
}

export function Extract() {
  return (
    <div className="mx-col">
      <ActivePulls />
      <Latest />
      <ChangedRecordsLine />
      <Schedules />
      <Objects />
      <History />
    </div>
  );
}
