"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { createModel, deleteModel } from "@/lib/api/v2/designer";
import { errorSentence } from "@/lib/api/v2/client";
import { formatDate } from "@/lib/format";
import { useModel, useModels, useReferenceModel } from "@/lib/v2/sys-queries";
import { useVersionsPage } from "@/lib/v2/runs-queries";
import { useV2Session } from "@/lib/v2/hooks";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import type { ModelSummary } from "@/types/process-model";
import { Button, Card, Confirm, DataTable, EmptyState, ErrorState, Field, FieldChip, Input, Select, Skeleton, StatTile, useToast, type Column } from "@/ui/kit";
import { SetupHead } from "@/ui/screens/setup/SetupHead";
import { Editor, Variants } from "@/ui/screens/object-tabs/ProcessDesign";
import { DesignerExports, DqOverlay, ModelSettings } from "@/ui/screens/setup/DesignerExtras";

/** Setup, process designer: the SAP reference processes, your own models, and the variants a run really followed. */
export function ProcessDesigner() {
  useInterfaceLang();
  const qc = useQueryClient();
  const toast = useToast();
  const me = useV2Session();
  const edit = me.can("analyse") || me.can("run_process_discovery");
  const models = useModels();
  const ref = useReferenceModel(true);
  const runs = useVersionsPage({ limit: 20 });
  const [open, setOpen] = useState<string | null>(null);
  const model = useModel(open);
  const [name, setName] = useState("");
  const [from, setFrom] = useState("reference");
  const [runId, setRunId] = useState("");
  const [removing, setRemoving] = useState<ModelSummary | null>(null);
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["v2", "process-models"] });
    void qc.invalidateQueries({ queryKey: ["v2", "process-model"] });
  };
  const create = async () => {
    if (!name.trim()) return toast(t("Give the model a name."), "bad");
    try {
      const r = await createModel(name.trim(), from);
      setName("");
      setOpen(r.model.id);
      toast(t("{name} created", { name: r.model.name }), "good");
      refresh();
    } catch (e) { toast(errorSentence(e, t("The model could not be created.")), "bad"); }
  };
  const remove = async (m: ModelSummary) => {
    setRemoving(null);
    try {
      await deleteModel(m.id);
      if (open === m.id) setOpen(null);
      toast(t("{name} deleted. Runs and readiness already computed stay.", { name: m.name }), "good");
      refresh();
    } catch (e) { toast(errorSentence(e, t("The model could not be deleted.")), "bad"); }
  };

  if (models.isLoading || ref.isLoading) return <Skeleton lines={8} label={t("Loading process models")} />;
  if (models.isError && ref.isError) return <ErrorState heading={t("Process models could not be loaded.")} retryLabel={t("Try again")} onRetry={() => { void models.refetch(); void ref.refetch(); }} />;
  const l1 = ref.data?.l1 ?? [];
  const list = models.data ?? [];
  const runRows = runs.data?.versions ?? [];
  const cols: Column<ModelSummary>[] = [
    { key: "n", label: t("Model"), render: (m) => <FieldChip code={m.id} description={m.name} /> },
    { key: "s", label: t("Status"), render: (m) => (m.status === "published" ? t("Published") : t("Draft")) },
    { key: "v", label: t("Version"), align: "end", render: (m) => <span className="mx-num">{m.current_version}</span> },
    { key: "u", label: t("Updated"), render: (m) => (m.updated_at ? formatDate(m.updated_at, "date") : "") },
    { key: "a", label: "", render: (m) => (
      <span className="mx-head-actions">
        <Button title={t("Open {name} for editing", { name: m.name })} onClick={() => setOpen(m.id)} aria-label={t("Open {name}", { name: m.name })}>{t("Open")}</Button>
        {edit ? <Button variant="ghost" title={t("Delete {name} and all its versions", { name: m.name })} onClick={() => setRemoving(m)} aria-label={t("Delete {name}", { name: m.name })}>{t("Delete")}</Button> : null}
      </span>
    ) },
  ];
  return (
    <div className="mx-col">
      <SetupHead at="process" crumb={t("Process designer")}
        headline={list.length ? t("{n} process models drawn over {m} reference processes.", { n: list.length, m: l1.length }) : t("No process model is drawn yet, {m} reference processes are ready to copy.", { m: l1.length })}
        lead={t("Start from the SAP reference, change it to how you work, and see which variants the data really follows.")}
        actions={<DesignerExports model={open && model.data ? model.data : null} />} />
      <dl className="mx-tiles">
        <StatTile label={t("Models")} value={list.length} note={t("Process models drawn by your team")} />
        <StatTile label={t("Reference processes")} value={l1.length} note={t("Level 1 processes from the reference library")} />
      </dl>
      <Card title={t("Reference processes")}>
        {l1.length ? <ul className="mx-col">{l1.map((x) => <li key={x.id}><FieldChip code={x.id} description={x.name} />{" "}<span className="mx-muted">{x.description}</span></li>)}</ul> : <EmptyState heading={t("The reference library is empty.")} />}
      </Card>
      <Card title={t("Your process models")}>
        {list.length ? <DataTable columns={cols} rows={list} rowKey={(m) => m.id} label={t("Your process models")} /> : <EmptyState heading={t("No process model exists yet.")} body={t("Create a process model to see how your processes run.")} />}
        {edit ? (
          <div className="mx-head-actions">
            <Field label={t("New model name")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
            <Field label={t("Copy from")}><Select value={from} onChange={(e) => setFrom(e.target.value)} options={[{ value: "reference", label: t("Reference model") }, ...list.map((m) => ({ value: m.id, label: m.name }))]} /></Field>
            <Button variant="primary" title={t("Create a model as a copy of the chosen one")} onClick={() => void create()}>{t("Create model")}</Button>
          </div>
        ) : null}
      </Card>
      {open ? (
        <Card title={t("Variants from a run")} sub={t("Choose the run whose documents decide which variants you see.")}>
          <Field label={t("Run")}><Select value={runId} onChange={(e) => setRunId(e.target.value)} options={[{ value: "", label: t("No run chosen") }, ...runRows.map((r) => ({ value: r.id, label: r.label ?? `${t("Run")} ${r.run_number ?? ""} (${formatDate(r.run_at, "date")})` }))]} /></Field>
        </Card>
      ) : null}
      {open ? (model.isLoading ? <Skeleton lines={4} label={t("Loading the model")} /> : model.data ? <>{edit ? <ModelSettings key={`s:${model.data.model.id}:${model.data.model.name}:${model.data.model.status}`} model={model.data} onSaved={refresh} /> : null}<DqOverlay model={model.data} runId={runId} runs={runRows.map((r) => ({ value: r.id, label: r.label ?? `${t("Run")} ${r.run_number ?? ""} (${formatDate(r.run_at, "date")})` }))} /><Editor key={`${model.data.model.id}:${model.data.version_no}`} data={model.data} module="" onChanged={refresh} /><Variants model={model.data} runId={runId || null} onChanged={refresh} /></> : <ErrorState heading={t("The model could not be loaded.")} />) : null}
      <Confirm open={removing !== null} danger title={t("Delete {name}?", { name: removing?.name ?? "" })} confirmLabel={t("Delete model")} cancelLabel={t("Cancel")} onConfirm={() => removing && void remove(removing)} onCancel={() => setRemoving(null)}>
        {t("Every version of this model is removed. Runs and readiness already computed stay.")}
      </Confirm>
    </div>
  );
}
