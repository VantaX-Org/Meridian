"use client";

import { useState } from "react";
import { createRunSchedule, deleteRunSchedule, patchRunSchedule, pauseRunSchedule, resumeRunSchedule, type RunSchedule, type SchedulePreset } from "@/lib/api/v2/admin";
import { useAutomationChain, useProfiles, useRunSchedule, useRunSchedules, useSyncRuns } from "@/lib/v2/admin-queries";
import { useSystemsExtended } from "@/lib/v2/runs-queries";
import { t, tx } from "@/lib/v2/i18n";
import { roleReason } from "@/lib/permissions";
import { ActionMenu, Button, Card, Code, Confirm, DataTable, EmptyState, ErrorState, Field, Input, Select, Sheet, Skeleton } from "@/ui/kit";
import { Row, Sec, useAct, when } from "./shared";
import { useCan } from "../common";
import { PullMode, usePullMode } from "@/ui/screens/runs/PullMode";

export function Schedules() {
  const q = useRunSchedules();
  const sys = useSystemsExtended();
  const chain = useAutomationChain();
  const { run, busy } = useAct("runschedules");
  const may = useCan()("manage_systems");
  const [system, setSystem] = useState("");
  const [modules, setModules] = useState("");
  const [preset, setPreset] = useState<SchedulePreset>("daily");
  const addList = modules.split(",").map((m) => m.trim()).filter(Boolean);
  const addPull = usePullMode(system, addList);
  const [edit, setEdit] = useState("");
  const [look, setLook] = useState("");
  const [drop, setDrop] = useState<RunSchedule | null>(null);
  const rows = q.data?.schedules ?? [];
  const systems = (sys.data as { id: string; name: string }[] | undefined) ?? [];
  return (
    <Sec title={t("Extraction schedules")} scope="schedules" q={[q]} context={t("{n} schedules", { n: rows.length })}
      facts={[t("{n} extraction schedules are set.", { n: rows.length })]}>
      <Card title={t("Automation chain")} sub={t("What runs on its own, in order: extract, checks, agents, report, monitoring.")}>
        {chain.isError ? <ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => void chain.refetch()} />
          : !chain.data ? <Skeleton lines={3} label={t("Loading {screen}", { screen: t("Automation chain") })} />
          : chain.data.stages.length === 0 ? <EmptyState heading={t("No automation stages reported.")} body={t("Stages appear once the platform reports its scheduled tasks.")} />
          : (
            <DataTable label={t("Automation chain")} rows={chain.data.stages} rowKey={(r) => r.stage} height={240}
              columns={[
                { key: "stage", label: t("Stage"), render: (r) => <Code code={r.stage} description={t("{n} tasks", { n: r.task_count })} /> },
                { key: "last", label: t("Last run"), render: (r) => when(r.last_at) },
                { key: "status", label: t("Status"), render: (r) => (r.last_status ? tx(r.last_status) : t("Not run yet")) },
                { key: "next", label: t("Next run"), render: (r) => when(r.next_run_at) },
              ]} />
          )}
      </Card>
      <Card title={t("Schedules")}>
        {rows.length === 0 ? <EmptyState heading={t("No extraction schedules yet.")} body={t("Add a schedule to extract on a regular day.")} /> : (
          <DataTable label={t("Extraction schedules")} rows={rows} rowKey={(r) => r.id} height={340}
            columns={[
              { key: "name", label: t("Schedule"), render: (r) => <Code code={r.name ?? r.id} description={r.system_name} /> },
              { key: "modules", label: t("Objects"), render: (r) => r.modules.map((m) => <Code key={m} code={m} />) },
              { key: "cadence", label: t("Runs"), render: (r) => r.cadence.preset ?? r.cadence.cron ?? "" },
              { key: "mode", label: t("Mode"), render: (r) => (r.extraction_mode === "delta" ? t("Changes only") : t("Full")) },
              { key: "next", label: t("Next run"), render: (r) => (r.active ? when(r.next_run_at) : t("Paused")) },
              { key: "last", label: t("Last run"), render: (r) => when(r.last_run_at) },
              { key: "act", label: t("Actions"), render: (r) => (
                <Row>
                  <Button variant="secondary" disabled={busy || !may} title={!may ? t("You need the manage systems permission.") : busy ? t("Working…") : undefined} onClick={() => run(() => (r.active ? pauseRunSchedule(r.id) : resumeRunSchedule(r.id)), r.active ? t("Schedule paused.") : t("Schedule resumed."))}>{r.active ? t("Pause") : t("Resume")}</Button>
                  <Button variant="ghost" disabled={!may} title={may ? undefined : t("You need the manage systems permission.")} onClick={() => setEdit(r.id)}>{t("Edit")}</Button>
                  <ActionMenu label={t("More actions")} items={[{ id: "del", label: t("Remove"), danger: true, disabled: busy || !may, title: busy ? t("Wait for the last action to finish.") : !may ? roleReason("manage_systems") : undefined, onClick: () => setDrop(r) }]} />
                </Row>
              ) },
            ]} />
        )}
        <Confirm open={drop !== null} danger title={t("Remove the schedule {name}", { name: drop?.name ?? drop?.id ?? "" })}
          confirmLabel={t("Remove the schedule")} cancelLabel={t("Cancel")}
          onConfirm={() => { const d = drop; setDrop(null); if (d) void run(() => deleteRunSchedule(d.id), t("Schedule removed.")); }} onCancel={() => setDrop(null)}>
          {t("Extractions of {system} stop running on this schedule. Past runs stay.", { system: drop?.system_name ?? "" })}
        </Confirm>
      </Card>
      <Card title={t("Add a schedule")}>
        <Row>
          <Field label={t("System")}>
            <Select value={system} onChange={(e) => setSystem(e.target.value)} options={[{ value: "", label: t("Choose a system") }, ...systems.map((s) => ({ value: s.id, label: s.name }))]} />
          </Field>
          <Field label={t("Objects")} hint={t("Object keys, separated by commas.")}><Input value={modules} onChange={(e) => setModules(e.target.value)} /></Field>
          <Field label={t("Runs")}>
            <Select value={preset} onChange={(e) => setPreset(e.target.value as SchedulePreset)} options={[{ value: "hourly", label: t("Hourly") }, { value: "daily", label: t("Daily") }, { value: "weekdays", label: t("Weekdays") }, { value: "weekly", label: t("Weekly") }, { value: "monthly", label: t("Monthly") }]} />
          </Field>
          <Button variant="primary" disabled={busy || !may || !system || !modules.trim()}
            title={!may ? t("You need the manage systems permission.") : !system ? t("Choose a system first.") : !modules.trim() ? t("Type at least one object key first.") : t("Add the schedule with the pull chosen below.")}
            onClick={() => run(() => createRunSchedule({ system_id: system, modules: addList, preset, extraction_mode: addPull.delta ? "delta" : "full" }), t("Schedule added."))}>{t("Add schedule")}</Button>
        </Row>
        <PullMode pull={addPull} compact />
      </Card>
      <Card title={t("Extraction history")} sub={t("Profiles and sync runs of one system.")}>
        <Field label={t("System")}>
          <Select value={look} onChange={(e) => setLook(e.target.value)} options={[{ value: "", label: t("Choose a system") }, ...systems.map((s) => ({ value: s.id, label: s.name }))]} />
        </Field>
        {look && <History key={look} systemId={look} />}
      </Card>
      <Sheet open={!!edit} onClose={() => setEdit("")} label={t("Edit schedule")} closeLabel={t("Close")}>
        {edit && <EditSchedule key={edit} id={edit} onDone={() => setEdit("")} />}
      </Sheet>
    </Sec>
  );
}

const presets = (): { value: SchedulePreset; label: string }[] => [
  { value: "hourly", label: t("Hourly") }, { value: "daily", label: t("Daily") }, { value: "weekdays", label: t("Weekdays") }, { value: "weekly", label: t("Weekly") }, { value: "monthly", label: t("Monthly") },
];

/** Reads the schedule from the server, then sends only the keys the person changed. */
function EditSchedule({ id, onDone }: { id: string; onDone: () => void }) {
  const q = useRunSchedule(id);
  if (q.isError) return <ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  if (!q.data) return <Skeleton lines={4} label={t("Loading {screen}", { screen: t("Edit schedule") })} />;
  return <EditForm s={q.data} onDone={onDone} />;
}

function EditForm({ s, onDone }: { s: RunSchedule; onDone: () => void }) {
  const { run, busy } = useAct("runschedules");
  const may = useCan()("manage_systems");
  const [name, setName] = useState(s.name ?? "");
  const [modules, setModules] = useState(s.modules.join(", "));
  const [preset, setPreset] = useState<string>(s.cadence.preset ?? "");
  const list = modules.split(",").map((m) => m.trim()).filter(Boolean);
  const pull = usePullMode(s.system_id, list, {}, s.extraction_mode === "delta");
  const mode = pull.q.data ? (pull.delta ? "delta" : "full") : s.extraction_mode;
  const body = {
    ...(name.trim() !== (s.name ?? "") ? { name: name.trim() } : {}),
    ...(list.join(",") !== s.modules.join(",") ? { modules: list } : {}),
    ...(preset && preset !== (s.cadence.preset ?? "") ? { preset: preset as SchedulePreset } : {}),
    ...(mode !== s.extraction_mode ? { extraction_mode: mode as "full" | "delta" } : {}),
  };
  const save = async () => { if (await run(() => patchRunSchedule(s.id, body), t("Schedule saved."))) onDone(); };
  return (
    <form className="mx-col" onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <p className="mx-muted">{s.system_name}</p>
      <Field label={t("Name")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label={t("Objects")} hint={t("Object keys, separated by commas.")}><Input value={modules} onChange={(e) => setModules(e.target.value)} /></Field>
      <Field label={t("Runs")} hint={s.cadence.preset ? undefined : t("Now on a custom cron: {cron}.", { cron: s.cadence.cron ?? "" })}>
        <Select value={preset} onChange={(e) => setPreset(e.target.value)} options={[{ value: "", label: s.cadence.preset ? t("Choose a cadence") : t("Keep the cron") }, ...presets()]} />
      </Field>
      <PullMode pull={pull} compact />
      <div><Button variant="primary" type="submit" disabled={busy || !may || Object.keys(body).length === 0 || list.length === 0}
        title={!may ? t("You need the manage systems permission.") : list.length === 0 ? t("Type at least one object key first.") : Object.keys(body).length === 0 ? t("Nothing changed yet.") : t("Save the changes to this schedule.")}>{t("Save schedule")}</Button></div>
    </form>
  );
}

/** The system's sync profiles and its latest sync runs. */
function History({ systemId }: { systemId: string }) {
  const p = useProfiles(systemId);
  const r = useSyncRuns(systemId);
  if (p.isError || r.isError) return <ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => { void p.refetch(); void r.refetch(); }} />;
  if (p.isLoading || r.isLoading) return <Skeleton lines={4} label={t("Loading {screen}", { screen: t("Extraction history") })} />;
  const profiles = p.data ?? [];
  const runs = r.data ?? [];
  const name = (id: string) => profiles.find((x) => x.id === id)?.domain ?? id;
  return (
    <>
      {profiles.length === 0 ? <EmptyState heading={t("No sync profiles for this system.")} body={t("Profiles appear when a schedule has run.")} /> : (
        <DataTable label={t("Sync profiles")} rows={profiles} rowKey={(x) => x.id} height={200}
          columns={[
            { key: "domain", label: t("Object"), render: (x) => <Code code={x.domain} description={x.tables.join(", ")} /> },
            { key: "cron", label: t("Runs"), render: (x) => x.schedule_cron ?? t("Manual") },
            { key: "mode", label: t("Mode"), render: (x) => (x.extraction_mode === "delta" ? t("Changes only") : t("Full")) },
            { key: "state", label: t("Status"), render: (x) => (x.active ? t("Active") : t("Paused")) },
            { key: "last", label: t("Last run"), render: (x) => when(x.last_run_at) },
          ]} />
      )}
      {runs.length === 0 ? <EmptyState heading={t("No sync runs yet.")} body={t("Runs are listed here once an extraction has started.")} /> : (
        <DataTable label={t("Sync runs")} rows={runs} rowKey={(x) => x.id} height={240}
          columns={[
            { key: "obj", label: t("Object"), render: (x) => name(x.profile_id) },
            { key: "start", label: t("Started"), render: (x) => when(x.started_at) },
            { key: "rows", label: t("Rows read"), render: (x) => x.rows_extracted },
            { key: "status", label: t("Status"), render: (x) => <>{tx(x.status)}{x.error_detail ? `: ${x.error_detail}` : ""}</> },
          ]} />
      )}
    </>
  );
}
