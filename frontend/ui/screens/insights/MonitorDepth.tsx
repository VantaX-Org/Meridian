"use client";

/** Design D Monitor depth: score since the last load against the 70/85 gates, the automation chain with its schedules, and the audit trail check. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getAutomationChain, type ChainStage } from "@/lib/api/v2/automation";
import { errorSentence } from "@/lib/api/v2/client";
import { exportAudit, getAuditSummary, patchRunSchedule, pauseRunSchedule, resumeRunSchedule, verifyAudit, type SchedulePreset } from "@/lib/api/v2/admin";
import { useFixture } from "@/lib/api/v2/fixture";
import { getLoadEvents } from "@/lib/api/v2/migration";
import { getScoreHistory } from "@/lib/api/v2/score";
import { roleReason, useCan } from "@/lib/permissions";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Button, Card, DataTable, EmptyState, ErrorState, RunLines, Skeleton, useToast, type RunPoint } from "@/ui/kit";
import { day, n0 } from "./shared";

const STAGE: Record<ChainStage, () => string> = {
  extract: () => t("Extract"), checks: () => t("Checks"), agents: () => t("Agents"), report: () => t("Report"), monitoring: () => t("Monitoring"),
};
const PRESETS: SchedulePreset[] = ["hourly", "daily", "weekdays", "weekly", "monthly"];
const PRESET: Record<SchedulePreset, () => string> = {
  hourly: () => t("Every hour"), daily: () => t("Every day"), weekdays: () => t("Every weekday"), weekly: () => t("Every week"), monthly: () => t("Every month"),
};

function SinceLoad() {
  const fx = useFixture();
  const hist = useQuery({ queryKey: ["ui", "monitor", fx, "score-history"], queryFn: getScoreHistory });
  const events = useQuery({ queryKey: ["ui", "monitor", fx, "load-events"], queryFn: getLoadEvents });
  if (hist.isLoading || events.isLoading) return <Skeleton lines={3} label={t("Loading the score history")} />;
  if (hist.isError || events.isError) return <ErrorState body={errorSentence(hist.error ?? events.error, t("The score history could not be loaded"))} onRetry={() => { void hist.refetch(); void events.refetch(); }} />;
  const loadedAt = (events.data?.items ?? []).map((e) => e.exported_at).filter((x): x is string => !!x).sort().pop();
  if (!loadedAt) return <EmptyState heading={t("Nothing is loaded yet")} body={t("The score line starts when the first load file is built.")} />;
  const points: RunPoint[] = (hist.data?.history ?? [])
    .filter((h) => h.run_at > loadedAt)
    .sort((a, b) => a.run_at.localeCompare(b.run_at))
    .map((h, i) => ({ n: i + 1, axis: day(h.run_at), shown: h.at_the_time.composite, measured: h.under_current.composite }));
  if (points.length < 2) return <EmptyState heading={t("Not enough runs since the load")} body={t("The line needs two scored runs after {d}. {n} so far.", { d: day(loadedAt), n: points.length })} />;
  return <RunLines points={points} ariaLabel={t("Score of each run since the load on {d}", { d: day(loadedAt) })} labels={{ shown: t("Shown"), measured: t("Measured"), go: t("Go"), gate: t("Gate") }} />;
}

function Chain() {
  const fx = useFixture();
  const can = useCan();
  const toast = useToast();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["ui", "monitor", fx, "chain"], queryFn: getAutomationChain });
  const why = can("manage_settings") ? undefined : roleReason("manage_settings");
  const done = () => qc.invalidateQueries({ queryKey: ["ui", "monitor", fx, "chain"] });
  const fail = (e: unknown) => toast(errorSentence(e, t("The schedule could not be changed")), "bad");
  const toggle = useMutation({
    mutationFn: ({ id, active }: { id: string; active: boolean }) => (active ? pauseRunSchedule(id) : resumeRunSchedule(id)),
    onSuccess: () => { toast(t("Schedule changed"), "good"); void done(); }, onError: fail,
  });
  const edit = useMutation({
    mutationFn: ({ id, preset }: { id: string; preset: SchedulePreset }) => patchRunSchedule(id, { preset }),
    onSuccess: () => { toast(t("Schedule changed"), "good"); void done(); }, onError: fail,
  });
  if (q.isLoading) return <Skeleton lines={4} label={t("Loading the automation chain")} />;
  if (q.isError) return <ErrorState body={errorSentence(q.error, t("The automation chain could not be loaded"))} onRetry={() => void q.refetch()} />;
  const stages = q.data?.stages ?? [];
  const schedules = q.data?.schedules ?? [];
  return (
    <>
      {stages.length === 0 ? <EmptyState heading={t("No stage reported")} body={t("The chain shows once a task has run.")} /> : (
        <DataTable label={t("Automation chain")} rows={stages} rowKey={(s) => s.stage} columns={[
          { key: "s", label: t("Stage"), render: (s) => STAGE[s.stage]() },
          { key: "l", label: t("Last run"), render: (s) => (s.last_at ? `${day(s.last_at)}${s.last_status ? `, ${s.last_status}` : ""}` : t("Never run")) },
          { key: "n", label: t("Next run"), render: (s) => day(s.next_run_at) },
          { key: "r", label: t("Runs in 7 days"), render: (s) => n0(s.runs_7d) },
          { key: "f", label: t("Failed"), render: (s) => n0(s.failed_7d) },
        ]} />
      )}
      {schedules.length === 0 ? <EmptyState heading={t("No schedule yet")} body={t("A schedule you create in Settings appears here.")} /> : (
        <DataTable label={t("Schedules")} rows={schedules} rowKey={(s) => s.id} columns={[
          { key: "n", label: t("Schedule"), render: (s) => s.name ?? s.system_name ?? s.id.slice(0, 8) },
          { key: "c", label: t("Cadence"), render: (s) => s.schedule_cron ?? "" },
          { key: "a", label: t("State"), render: (s) => (s.active ? t("Active") : t("Paused")) },
          { key: "e", label: t("Edit schedule"), render: (s) => (
            <select aria-label={t("Edit schedule")} title={why ?? t("Change how often this schedule runs")} disabled={!!why || edit.isPending} defaultValue=""
              onChange={(e) => { if (e.target.value) edit.mutate({ id: s.id, preset: e.target.value as SchedulePreset }); }}>
              <option value="">{t("Change cadence")}</option>
              {PRESETS.map((p) => <option key={p} value={p}>{PRESET[p]()}</option>)}
            </select>
          ) },
          { key: "p", label: t("Pause schedule"), render: (s) => (
            <Button variant="secondary" disabled={!!why || toggle.isPending} title={why ?? (s.active ? t("Stop this schedule from running") : t("Let this schedule run again"))}
              onClick={() => toggle.mutate({ id: s.id, active: s.active })}>{s.active ? t("Pause schedule") : t("Resume schedule")}</Button>
          ) },
        ]} />
      )}
    </>
  );
}

function Trail() {
  const toast = useToast();
  const summary = useQuery({ queryKey: ["ui", "monitor", "audit-summary"], queryFn: getAuditSummary });
  const verify = useMutation({ mutationFn: verifyAudit, onError: (e) => toast(errorSentence(e, t("The trail could not be verified")), "bad") });
  const exp = useMutation({
    mutationFn: () => exportAudit("xlsx"),
    onSuccess: (f) => toast(t("Saved {name}.", { name: f }), "good"),
    onError: (e) => toast(errorSentence(e, t("The trail could not be exported")), "bad"),
  });
  const v = verify.data;
  const rows = (summary.data?.summary ?? []).slice(0, 6);
  return (
    <>
      <div className="mx-ld-actions">
        <Button variant="secondary" disabled={verify.isPending} title={t("Re-check every audit row against its chain")} onClick={() => verify.mutate()}>{t("Verify now")}</Button>
        <Button variant="secondary" disabled={exp.isPending} title={t("Save the audit trail as an Excel workbook")} onClick={() => exp.mutate()}>{t("Export the trail")}</Button>
      </div>
      {verify.isError ? <ErrorState body={errorSentence(verify.error, t("The trail could not be verified"))} /> : v ? (
        <p role="status">{v.ok
          ? t("The trail is intact. {n} rows checked.", { n: n0(v.rows_checked) })
          : t("The trail is broken. {n} rows checked. {e}", { n: n0(v.rows_checked), e: v.errors[0] ?? "" })}</p>
      ) : <p className="mx-muted">{t("Verify now to check the trail.")}</p>}
      {summary.isError ? <ErrorState body={errorSentence(summary.error, t("The audit events could not be loaded"))} onRetry={() => void summary.refetch()} /> : rows.length === 0 ? (
        <EmptyState heading={t("No event recorded")} body={t("Every change to the data is recorded here.")} />
      ) : (
        <DataTable label={t("Audit events")} rows={rows} rowKey={(r) => `${r.action}/${r.entity_type ?? ""}`} columns={[
          { key: "a", label: t("Action"), render: (r) => r.action },
          { key: "e", label: t("Object type"), render: (r) => r.entity_type ?? "" },
          { key: "c", label: t("Events"), render: (r) => n0(r.count) },
        ]} />
      )}
    </>
  );
}

export function MonitorDepth() {
  useInterfaceLang();
  return (
    <>
      <Card title={t("Score since the load")} sub={t("Each run after the last load, against the 70 and 85 gates")}><SinceLoad /></Card>
      <Card title={t("Automation chain")} sub={t("Extract, checks, agents, report, monitoring")}><Chain /></Card>
      <Card title={t("Audit trail")} sub={t("Tamper check and export")}><Trail /></Card>
    </>
  );
}
