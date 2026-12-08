"use client";

/** The working tabs under the Load stage: plan, field mapping, simulation, return to source and the SF workbook. */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { listPlans, type MovePlan } from "@/lib/api/next/move";
import { useLoadRuns, useLoadSimulation } from "@/lib/api/next/load";
import { getRequests, useRequest } from "@/lib/api/next/approvals";
import { getModuleFieldMappings } from "@/lib/api/field-mappings";
import { createSimulation, getSimulation, isDone } from "@/lib/api/v2/simulations";
import { createBatchFromSimulation } from "@/lib/api/remediation";
import { checkWriteback, getWritebackRequests } from "@/lib/api/v2/golden-writeback";
import { getGoldenRecords } from "@/lib/api/v2/mdm";
import { uploadTemplate } from "@/lib/api/v2/migration";
import { Badge, Button, Card, DataTable, Field, FieldChip, ImportDialog, Input, Select, TabPanel, Tabs, useTab, useToast } from "@/ui/kit";
import { Panel, useMove } from "@/ui/screens/move/shared";
import { humanize, useHref } from "./common";
import { invalidateLoad } from "./hooks";

const IDS = ["plan", "mapping", "simulation", "return", "workbook"] as const;

/** The modules the move touches: those in the plans and the runs, or the first licensed object as a prefilled suggestion. */
function useModules(plans: MovePlan[] | undefined) {
  const runs = useLoadRuns();
  const all = [...(plans ?? []).flatMap((p) => p.modules), ...(runs.data ?? []).flatMap((r) => r.modules)];
  const mods = [...new Set(all)];
  return mods.length ? mods : ["material"];
}

export function LoadTabs() {
  useInterfaceLang();
  const [tab, setTab] = useTab(IDS, "plan");
  const plans = useMove(["plans"], listPlans);
  const mods = useModules(plans.data);
  const items = [
    { id: "plan", label: t("Plan") }, { id: "mapping", label: t("Field mapping") }, { id: "simulation", label: t("Simulation") },
    { id: "return", label: t("Return to source") }, { id: "workbook", label: t("SF workbook") },
  ];
  return (
    <>
      <Tabs idBase="load" label={t("Parts of the move")} items={items} value={tab} onChange={(id) => setTab(id as (typeof IDS)[number])} />
      <TabPanel idBase="load" value="plan"><PlanTab plans={plans} /></TabPanel>
      <TabPanel idBase="load" value="mapping"><MappingTab mods={mods} /></TabPanel>
      <TabPanel idBase="load" value="simulation"><SimulationTab /></TabPanel>
      <TabPanel idBase="load" value="return"><ReturnTab /></TabPanel>
      <TabPanel idBase="load" value="workbook"><WorkbookTab mods={mods} /></TabPanel>
    </>
  );
}

const modOptions = (mods: string[]) => mods.map((m) => ({ value: m, label: `${m} ${humanize(m)}` }));

function PlanTab({ plans }: { plans: Parameters<typeof Panel<MovePlan[]>>[0]["q"] }) {
  const href = useHref();
  return (
    <Card title={t("Move plans")} sub={t("Each plan moves objects with their history, wave by wave.")}>
      <Panel q={plans} what={t("the move plans")} isEmpty={(d) => d.length === 0}
        empty={{ heading: t("No move plan yet"), body: t("Plan the move to a new instance to see its waves here."), action: <Button variant="secondary" href={href("/load/move")} title={t("Open the move to the new instance")}>{t("Plan the move")}</Button> }}>
        {(rows) => (
          <DataTable id="load-plans" viewMenu label={t("Move plans")} rows={rows} rowKey={(p) => p.id}
            columns={[
              { key: "p", label: t("Plan"), render: (p) => <a href={href(`/load/move?plan=${encodeURIComponent(p.id)}`)} title={t("Open this plan")}>{p.source} {"->"} {p.target}</a> },
              { key: "m", label: t("Objects"), render: (p) => p.modules.map((m) => <FieldChip key={m} code={m} description={humanize(m)} />) },
              { key: "w", label: t("Waves"), align: "end", sort: (p) => p.waves.length, render: (p) => p.waves.length },
              { key: "mode", label: t("Mode"), render: (p) => (p.mode === "cleansed" ? t("Cleansed") : t("As is")) },
              { key: "s", label: t("Status"), render: (p) => <Badge tone={p.status === "ready" ? "good" : p.status === "failed" ? "bad" : undefined}>{p.status === "ready" ? t("Ready") : p.status === "failed" ? t("Failed") : t("Building")}</Badge> },
            ]} />
        )}
      </Panel>
    </Card>
  );
}

function MappingTab({ mods }: { mods: string[] }) {
  const [pick, setPick] = useState("");
  const mod = mods.includes(pick) ? pick : mods[0];
  const q = useMove(["mappings", mod], () => getModuleFieldMappings(mod));
  return (
    <Card title={t("Field mapping")} sub={t("How each standard field maps to the field in the customer system.")}>
      <Field label={t("Object")}><Select value={mod} onChange={(e) => setPick(e.target.value)} options={modOptions(mods)} title={t("Choose the object whose mapping to show")} /></Field>
      <Panel q={q} what={t("the field mapping")} isEmpty={(d) => d.mappings.length === 0}
        empty={{ heading: t("No field is mapped for this object"), body: t("Upload the new system's workbook to map its fields.") }}>
        {(d) => (
          <DataTable id="load-mapping" viewMenu label={t("Field mapping")} rows={d.mappings} rowKey={(m) => m.id}
            columns={[
              { key: "s", label: t("Standard field"), sort: (m) => m.standard_field, render: (m) => <FieldChip code={m.standard_field} description={m.standard_label ?? undefined} /> },
              { key: "c", label: t("Customer field"), render: (m) => (m.customer_field ? <FieldChip code={m.customer_field} description={m.customer_label ?? undefined} /> : t("Not mapped")) },
              { key: "d", label: t("Type"), render: (m) => m.data_type },
              { key: "m", label: t("Mapped"), render: (m) => <Badge tone={m.is_mapped ? "good" : undefined}>{m.is_mapped ? t("Mapped") : t("Open")}</Badge> },
            ]} />
        )}
      </Panel>
    </Card>
  );
}

function SimulationTab() {
  const toast = useToast();
  const runs = useLoadRuns();
  const list = runs.data ?? [];
  const [pick, setPick] = useState("");
  const run = list.find((r) => r.id === pick) ?? list[0];
  const sim = useLoadSimulation(run?.id ?? null);
  const [simId, setSimId] = useState<string | null>(null);
  const [name, setName] = useState(() => t("Fix batch from the move simulation"));
  const state = useQuery({ queryKey: ["ui", "move", "sim", simId], queryFn: () => getSimulation(simId as string), enabled: !!simId, retry: false, refetchInterval: (q) => (q.state.data && (q.state.data.status === "completed" || q.state.data.status === "failed") ? false : 2000) });
  const start = useMutation({ mutationFn: () => createSimulation({ version_id: run?.source_version_id ?? "", all_rule_fixes: true }), onSuccess: (r) => setSimId(r.simulation_id), onError: () => toast(t("The simulation could not start"), "bad") });
  const batch = useMutation({ mutationFn: () => createBatchFromSimulation(name, simId as string), onSuccess: (b) => toast(t("Draft batch kept with {n} items", { n: b.items }), "good"), onError: () => toast(t("The batch could not be made. The simulation may have expired."), "bad") });
  const done = state.data && isDone(state.data) ? state.data : null;
  return (
    <>
      <Card title={t("Load simulation")} sub={t("What would load and what would fail, before anything moves.")}>
        {list.length ? <Field label={t("Run")}><Select value={run?.id ?? ""} onChange={(e) => setPick(e.target.value)} options={list.map((r) => ({ value: r.id, label: `${r.id.slice(0, 8)} ${r.modules.join(", ")}` }))} title={t("Choose the migration run to simulate")} /></Field> : null}
        <Panel q={sim} what={t("the load simulation")} isEmpty={() => !run} empty={{ heading: t("No migration run yet"), body: t("Start a dry run to see what would load.") }}>
          {(s) => (
            <DataTable id="load-sim" viewMenu label={t("Load simulation")} rows={s.objects} rowKey={(o) => o.module}
              columns={[
                { key: "o", label: t("Object"), render: (o) => <FieldChip code={o.module} description={o.label || humanize(o.module)} /> },
                { key: "r", label: t("Records"), align: "end", sort: (o) => o.records, render: (o) => o.records },
                { key: "l", label: t("Would load"), align: "end", sort: (o) => o.would_load, render: (o) => o.would_load },
                { key: "f", label: t("Would fail"), align: "end", sort: (o) => o.would_fail, render: (o) => o.would_fail },
                { key: "p", label: t("Provisional"), align: "end", render: (o) => o.provisional },
              ]} />
          )}
        </Panel>
      </Card>
      <Card title={t("Turn the simulation into a fix batch")} sub={t("Every record fix the simulation proposes becomes a draft batch you can review.")}>
        <Field label={t("Batch name")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <div className="mx-row-acts">
          <Button variant="secondary" disabled={!run?.source_version_id || start.isPending} onClick={() => start.mutate()} title={t("Simulate the fixes against the source version of this run")}>{t("Run the fix simulation")}</Button>
          <Button variant="secondary" disabled={!done || !name.trim() || batch.isPending} onClick={() => batch.mutate()} title={t("Make a draft remediation batch from the finished simulation")}>{t("Make the batch")}</Button>
        </div>
        {simId && !done ? <p className="mx-muted">{state.data?.status === "failed" ? t("The simulation failed.") : t("The simulation is running.")}</p> : null}
      </Card>
    </>
  );
}

function ReturnTab() {
  const href = useHref();
  const toast = useToast();
  const reqs = useMove(["wb-requests"], () => getRequests());
  const [sel, setSel] = useState<string | null>(null);
  const detail = useRequest(sel);
  const golden = useMove(["golden-first"], () => getGoldenRecords("material", 1));
  const [rid, setRid] = useState<string | null>(null);
  const id = rid ?? golden.data?.records[0]?.id ?? "";
  const rec = useMove(["wb-record", id], () => getWritebackRequests(id), !!id);
  const check = useMutation({ mutationFn: () => checkWriteback(id), onSuccess: (p) => toast(p.message || t("The plan was checked. Nothing was written."), "good"), onError: () => toast(t("The check could not run"), "bad") });
  return (
    <>
      <Card title={t("Return to source requests")} sub={t("Cleaned values sent back to the old system need a second person to approve.")}>
        <Panel q={reqs} what={t("the write-back requests")} isEmpty={(d) => d.items.length === 0} empty={{ heading: t("No write-back request yet"), body: t("Requests appear here when a fix is filed for approval.") }}>
          {(d) => (
            <DataTable id="load-wb" viewMenu label={t("Write-back requests")} rows={d.items} rowKey={(r) => r.id}
              columns={[
                { key: "i", label: t("Request"), render: (r) => <button type="button" className="mx-hit" title={t("Show the changes of this request")} onClick={() => setSel(r.id)}>{r.id.slice(0, 8)}</button> },
                { key: "m", label: t("Object"), render: (r) => (r.module ? <FieldChip code={r.module} description={humanize(r.module)} /> : "") },
                { key: "c", label: t("Rule"), render: (r) => (r.check_id ? <FieldChip code={r.check_id} description={r.rule_message ?? undefined} /> : "") },
                { key: "s", label: t("State"), render: (r) => r.state },
                { key: "n", label: t("Records"), align: "end", sort: (r) => r.records_updated, render: (r) => r.records_updated },
              ]} />
          )}
        </Panel>
        {sel ? (
          <Panel q={detail} what={t("this request")}>
            {(r) => (
              <DataTable id="load-wb-one" label={t("Changes in this request")} rows={r.changes} rowKey={(c) => `${c.record_key}.${c.field}`}
                columns={[
                  { key: "k", label: t("Record"), render: (c) => c.record_key },
                  { key: "f", label: t("Field"), render: (c) => <FieldChip code={c.field} description={c.reason ?? undefined} /> },
                  { key: "b", label: t("Before"), render: (c) => c.before ?? "" },
                  { key: "a", label: t("After"), render: (c) => c.after },
                ]} />
            )}
          </Panel>
        ) : null}
      </Card>
      <Card title={t("Check a golden record")} sub={t("See the write-back plan for one record. This writes nothing.")}>
        <Field label={t("Golden record")}><Input value={id} onChange={(e) => setRid(e.target.value)} /></Field>
        <div className="mx-row-acts">
          <Button variant="secondary" disabled={!id || check.isPending} onClick={() => check.mutate()} title={t("Check the plan as an apply-permission holder")}>{t("Check the write-back")}</Button>
          <Button variant="ghost" href={href("/mdm/golden")} title={t("Choose another golden record")}>{t("Choose another record")}</Button>
        </div>
        {id ? (
          <Panel q={rec} what={t("the record requests")} isEmpty={(d) => d.length === 0} empty={{ heading: t("This record has no write-back request") }}>
            {(rows) => (
              <DataTable id="load-wb-rec" label={t("Requests of this record")} rows={rows} rowKey={(r) => r.id}
                columns={[
                  { key: "i", label: t("Request"), render: (r) => r.id.slice(0, 8) },
                  { key: "s", label: t("Status"), render: (r) => r.status },
                  { key: "by", label: t("Requested by"), render: (r) => r.requested_by ?? "" },
                ]} />
            )}
          </Panel>
        ) : null}
      </Card>
    </>
  );
}

function WorkbookTab({ mods }: { mods: string[] }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [pick, setPick] = useState("");
  const mod = mods.includes(pick) ? pick : mods[0];
  return (
    <Card title={t("SuccessFactors workbook")} sub={t("The new system's workbook is the input. Upload it and the load fills it.")}>
      <Field label={t("Object")}><Select value={mod} onChange={(e) => setPick(e.target.value)} options={modOptions(mods)} title={t("Choose the object this workbook is for")} /></Field>
      <Button variant="secondary" onClick={() => setOpen(true)} title={t("Upload the target workbook for this object")}>{t("Upload the workbook")}</Button>
      <ImportDialog open={open} onClose={() => setOpen(false)} label={t("Upload the workbook")} closeLabel={t("Close")}
        accept=".xlsx,.xlsm,.csv" fileLabel={t("Choose a workbook file")} hint={t("Drop the target workbook.")} target={t("PROD")}
        apply={async (f) => { await uploadTemplate(mod, f, f.name.replace(/\.[^.]+$/, "")); void invalidateLoad(qc); return t("Workbook kept"); }} />
    </Card>
  );
}
