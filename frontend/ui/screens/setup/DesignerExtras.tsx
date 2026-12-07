"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getOverlay, patchModel, type ModelWithDocument } from "@/lib/api/v2/designer";
import { errorSentence } from "@/lib/api/v2/client";
import { exportDesigner } from "@/lib/api/v2/setup-d";
import { useFixture } from "@/lib/api/v2/fixture";
import { t } from "@/lib/v2/i18n";
import { pct } from "@/ui/screens/rules/format";
import type { DqColour } from "@/types/process-model";
import { ActionMenu, Badge, Button, Card, DataTable, EmptyState, Field, FieldChip, Input, Select, Skeleton, useToast, type Column } from "@/ui/kit";

const fail = (toast: ReturnType<typeof useToast>) => (e: unknown) => toast(errorSentence(e, t("The file could not be made.")), "bad");

/** The designer's export menu: the reference always, the open model when one is open. */
export function DesignerExports({ model }: { model: ModelWithDocument | null }) {
  const toast = useToast();
  const go = (kind: "pptx" | "signavio", id: string | "reference", version?: number) => void exportDesigner(kind, id, version).catch(fail(toast));
  const items = [
    { id: "ref-pptx", label: t("Reference processes as PowerPoint"), title: t("Download every reference process as slides"), onClick: () => go("pptx", "reference") },
    { id: "ref-sig", label: t("Reference processes for Signavio"), title: t("Download the reference processes as Signavio JSON"), onClick: () => go("signavio", "reference") },
    ...(model ? [
      { id: "m-pptx", label: t("{name} as PowerPoint", { name: model.model.name }), title: t("Download version {v} of the open model as slides", { v: model.version_no }), onClick: () => go("pptx", model.model.id, model.version_no) },
      { id: "m-sig", label: t("{name} for Signavio", { name: model.model.name }), title: t("Download version {v} of the open model as Signavio JSON", { v: model.version_no }), onClick: () => go("signavio", model.model.id, model.version_no) },
    ] : []),
  ];
  return <ActionMenu label={t("Export")} title={t("Download process models as PowerPoint or Signavio files")} items={items} />;
}

/** PATCH /process-designer/models/{id}: rename the open model or publish it. */
export function ModelSettings({ model, onSaved }: { model: ModelWithDocument; onSaved: () => void }) {
  const toast = useToast();
  const [name, setName] = useState(model.model.name);
  const [status, setStatus] = useState<"draft" | "published">(model.model.status === "published" ? "published" : "draft");
  const [busy, setBusy] = useState(false);
  const changed = name.trim() !== model.model.name || status !== model.model.status;
  const save = async () => {
    if (!name.trim()) return toast(t("Give the model a name."), "bad");
    setBusy(true);
    try {
      const r = await patchModel(model.model.id, { name: name.trim(), status });
      toast(t("{name} saved as {status}", { name: r.name, status: r.status === "published" ? t("Published") : t("Draft") }), "good");
      onSaved();
    } catch (e) { toast(errorSentence(e, t("The model could not be saved.")), "bad"); } finally { setBusy(false); }
  };
  return (
    <Card title={t("Model name and status")} sub={t("A published model is the one readiness and runs compare against.")}>
      <div className="mx-head-actions">
        <FieldChip code={model.model.id} description={t("Model id")} />
        <Field label={t("Name")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label={t("Status")}><Select value={status} onChange={(e) => setStatus(e.target.value as "draft" | "published")} options={[{ value: "draft", label: t("Draft") }, { value: "published", label: t("Published") }]} /></Field>
        <Button variant="primary" title={t("Save the name and status of this model")} disabled={!changed || busy} onClick={() => void save()}>{t("Save")}</Button>
      </div>
    </Card>
  );
}

const TONE: Record<DqColour, "go" | "watch" | "stop"> = { green: "go", amber: "watch", red: "stop" };
const WORD = (c: DqColour) => (c === "green" ? t("Clean") : c === "amber" ? t("Watch") : t("Blocked"));

interface Row { id: string; level: "L4" | "L5"; name: string; tcode: string | null; status: DqColour | null; pass: number | null; affected: number | null; findings: number | null }

/** GET /process-designer/models/{id}/overlay/{version_id}: each L4 step and L5 activity coloured by the chosen run. */
export function DqOverlay({ model, runId, runs }: { model: ModelWithDocument; runId: string; runs: { value: string; label: string }[] }) {
  const fx = useFixture();
  const [pick, setPick] = useState(runId || runs[0]?.value || "");
  const run = runId || pick;
  const q = useQuery({ queryKey: ["v2", "process-model", "overlay", fx, model.model.id, model.version_no, run], queryFn: () => getOverlay(model.model.id, run), enabled: Boolean(run), retry: false });
  const rows: Row[] = [];
  if (q.data) {
    for (const a of model.document.l1) for (const b of a.l2) for (const c of b.l3) for (const d of c.l4) {
      const s = q.data.l4[d.id];
      rows.push({ id: d.id, level: "L4", name: d.name, tcode: d.tcode ?? null, status: s?.step_status ?? null, pass: null, affected: null, findings: s ? s.variants : null });
      for (const e of d.activities) {
        const o = q.data.activities[e.id];
        rows.push({ id: e.id, level: "L5", name: e.name, tcode: e.tcode, status: o?.dq_status ?? null, pass: o?.pass_rate ?? null, affected: o?.affected_count ?? null, findings: o?.finding_count ?? null });
      }
    }
  }
  const cols: Column<Row>[] = [
    { key: "l", label: t("Level"), render: (r) => <span className="mx-muted">{r.level}</span> },
    { key: "n", label: t("Step"), render: (r) => <FieldChip code={r.id} description={r.name} /> },
    { key: "t", label: t("Transaction"), render: (r) => (r.tcode ? <FieldChip code={r.tcode} description={t("Transaction code")} /> : null) },
    { key: "s", label: t("Data quality"), render: (r) => (r.status ? <Badge tone={TONE[r.status]}>{WORD(r.status)}</Badge> : <span className="mx-muted">{t("No checks")}</span>) },
    { key: "p", label: t("Pass rate"), align: "end", render: (r) => (r.pass === null ? "" : <span className="mx-num">{pct(r.pass)}</span>) },
    { key: "a", label: t("Records affected"), align: "end", render: (r) => (r.affected === null ? "" : <span className="mx-num">{r.affected}</span>) },
    { key: "f", label: t("Findings or variants"), align: "end", render: (r) => (r.findings === null ? "" : <span className="mx-num">{r.findings}</span>) },
  ];
  return (
    <Card title={t("Data quality on each step")} sub={t("Each L4 step and L5 activity of the open model, coloured by the checks of the chosen run.")}>
      {runId ? null : <Field label={t("Run")}><Select value={pick} onChange={(e) => setPick(e.target.value)} options={runs} /></Field>}
      {!run ? <EmptyState heading={t("No run has finished yet.")} body={t("Data quality appears here after the first run.")} />
        : q.isLoading ? <Skeleton lines={4} label={t("Loading data quality")} />
        : q.isError ? <p className="mx-muted">{t("Data quality could not be read for this run.")}</p>
        : rows.length ? <DataTable columns={cols} rows={rows} rowKey={(r) => `${r.level}:${r.id}`} label={t("Data quality on each step")} height={420} />
        : <EmptyState heading={t("The model has no L4 steps yet.")} />}
    </Card>
  );
}
