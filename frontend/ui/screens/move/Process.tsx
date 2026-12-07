"use client";

/** Noon line Process: the discovered flow with its data quality overlay, the designer models, and every export. */
import { useState } from "react";
import { whole } from "@/lib/v2/format";
import { useQueryClient } from "@tanstack/react-query";
import { getConformance, getDfg, getDiscoveryRuns, getVariants, type NodeStats } from "@/lib/api/v2/discovery";
import { getMiningOverview } from "@/lib/api/v2/mining";
import { getOverlay, listModels, patchModel, pptxExportUrl, signavioExportUrl } from "@/lib/api/process-designer";
import { useLoadRuns } from "@/lib/api/next/load";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { AletheiaInline, Badge, BarList, Button, Card, Code, DataTable, Field, Input, PageHeader, Select, StatTile, useAletheia, useAletheiaScope, useToast } from "@/ui/kit";
import { useCrumbs } from "@/ui/screens/flow";
import { useHref } from "@/ui/screens/load/common";
import { FlowGraph } from "@/ui/screens/mdm/catalogue/FlowGraph";
import { useSystemPick } from "@/ui/screens/mdm/catalogue/shared";
import { Panel, useMove } from "./shared";

const num = (n: number) => whole(n);
const pct = (n: number | null | undefined) => (n == null ? t("n/a") : `${Math.round(n * 100)}%`);
const STATUSES = ["draft", "published", "archived"];
const TONE = { green: "go", amber: "watch", red: "stop" } as const;
const STATUS_TEXT = () => ({ green: t("Clean"), amber: t("Watch"), red: t("Failing") });

export function Process() {
  useInterfaceLang();
  const href = useHref();
  const crumbs = useCrumbs();
  const chat = useAletheia();
  const toast = useToast();
  const qc = useQueryClient();
  const sys = useSystemPick();
  const runs = useLoadRuns();
  const version = runs.data?.find((r) => r.source_version_id)?.source_version_id ?? "";
  const disc = useMove(["process", "runs", sys.id], () => getDiscoveryRuns(sys.id), !!sys.id);
  const run = disc.data?.find((r) => r.status === "completed");
  const dfg = useMove(["process", "dfg", run?.id], () => getDfg(run?.id ?? "", null), !!run);
  const vars = useMove(["process", "variants", run?.id], () => getVariants(run?.id ?? ""), !!run);
  const conf = useMove(["process", "conformance", run?.id], () => getConformance(run?.id ?? ""), !!run);
  const mining = useMove(["process", "mining"], getMiningOverview);
  const models = useMove(["process", "models"], listModels);
  const [pick, setPick] = useState("");
  const model = models.data?.find((m) => m.id === pick) ?? models.data?.[0];
  const overlay = useMove(["process", "overlay", model?.id, version], () => getOverlay(model?.id ?? "", version), !!model && !!version);
  const [name, setName] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const worst = (dfg.data?.nodes ?? []).filter((n) => (n.dq_defects ?? 0) > 0).sort((a, b) => (b.dq_defects ?? 0) - (a.dq_defects ?? 0))[0];
  useAletheiaScope({
    key: "map/process",
    label: t("Asking about the process"),
    suggestions: [t("Which step causes the most defects?")],
    answer: () => worst
      ? { text: t("{step} carries the most data quality defects: {n}.", { step: worst.name, n: num(worst.dq_defects ?? 0) }), evidence: [worst.id] }
      : { text: t("No step carries a data quality defect."), evidence: [] },
  });

  const save = async () => {
    if (!model) return;
    setSaving(true);
    try {
      await patchModel(model.id, { name: name ?? model.name, status: status ?? model.status });
      await qc.invalidateQueries({ queryKey: ["ui", "move"] });
      toast(t("Model saved"), "good");
    } catch {
      toast(t("The model could not be saved"), "bad");
    } finally { setSaving(false); }
  };
  const links: { id: string; label: string; url: string; note: string }[] = [
    ...(model ? [
      { id: "m-pptx", label: t("Model as PowerPoint"), url: pptxExportUrl(model.id, model.current_version), note: t("The selected model, levels one to five") },
      { id: "m-sig", label: t("Model for Signavio"), url: signavioExportUrl(model.id, model.current_version, version || undefined), note: t("The selected model with the data quality overlay") },
    ] : []),
    { id: "r-pptx", label: t("Reference as PowerPoint"), url: pptxExportUrl("reference"), note: t("The reference process model") },
    { id: "r-sig", label: t("Reference for Signavio"), url: signavioExportUrl("reference"), note: t("The reference process model") },
  ];

  return (
    <>
      <PageHeader variant="stage" crumbs={crumbs("load")} title={t("Process")}
        lead={t("The procure-to-pay flow as it really runs, with the data quality of every step on it.")}
        actions={<Button variant="primary" size="xl" href={href("/work/findings")} title={t("Open the findings and fix the step with the most defects")}>{t("Fix the top cause")}</Button>} />
      <AletheiaInline variant="strip" title={t("Aletheia")} scope={t("process")} question={null}
        empty={t("There is nothing to explain yet. Discover a process first.")}
        answer={worst ? [t("{step} carries the most data quality defects: {n}.", { step: worst.name, n: num(worst.dq_defects ?? 0) })] : []}
        evidenceLabel={t("Evidence")} evidence={worst ? [{ id: worst.id, label: worst.name }] : []}
        actions={[
          { id: "lineage", label: t("Open lineage"), href: href("/map"), title: t("Trace the failing field back to its table") },
          { id: "chat", label: t("Ask Aletheia more"), onClick: () => chat.setOpen(true), title: t("Open the chat scoped to the process") },
        ]}
        askLabel={t("Ask about the process")} askPlaceholder={t("Ask about the process")} askButton={t("Ask")} onAsk={(q) => void chat.ask(q)} />

      <Card title={t("Discovered flow")} sub={run ? t("Latest completed discovery run") : t("No completed discovery run")} action={sys.control}>
        {!sys.id ? <p className="mx-muted">{sys.loading ? t("Loading") : t("No system is connected, so no flow can be discovered.")}</p> : (
          <Panel q={disc} what={t("the discovery runs")} isEmpty={() => !run}
            empty={{ heading: t("No discovery run has finished"), body: t("Start a discovery run on the system to see the flow.") }}>
            {() => (
              <Panel q={dfg} what={t("the discovered flow")} isEmpty={(d) => d.nodes.length === 0} empty={{ heading: t("The run found no steps"), body: t("Run discovery again once data is extracted.") }}>
                {(d) => (
                  <>
                    <FlowGraph dfg={d} onOpen={() => undefined} testId="process-flow" />
                    <BarList label={t("Defects per step")} items={d.nodes.filter((n) => n.dq_defects != null).map((n: NodeStats) => ({ id: n.id, label: n.name, value: n.dq_defects ?? 0, display: num(n.dq_defects ?? 0), sev: (n.dq_defects ?? 0) > 0 ? "high" : undefined }))} />
                  </>
                )}
              </Panel>
            )}
          </Panel>
        )}
      </Card>

      <div className="mx-col">
        <Card title={t("Paths and conformance")} sub={t("How cases really run against the happy path")}>
          {!run ? <p className="mx-muted">{t("Available once a discovery run has finished.")}</p> : (
            <>
              <Panel q={conf} what={t("the conformance")}>
                {(c) => <dl className="mx-tiles"><StatTile label={t("Fitness")} value={pct(c.fitness)} note={t("Share of cases that follow the happy path")} /><StatTile label={t("Extra steps")} value={num(c.extra.length)} note={t("Steps that are not in the model")} /></dl>}
              </Panel>
              <Panel q={vars} what={t("the variants")} isEmpty={(d) => d.items.length === 0} empty={{ heading: t("No variants found") }}>
                {(d) => (
                  <DataTable id="process-variants" label={t("Variants")} rows={d.items} rowKey={(v) => v.hash} height={260}
                    columns={[
                      { key: "p", label: t("Path"), render: (v) => v.activities.map((a) => <Code key={a} code={a} />) },
                      { key: "c", label: t("Cases"), align: "end", sort: (v) => v.case_count, render: (v) => num(v.case_count) },
                      { key: "f", label: t("Fitness"), align: "end", render: (v) => pct(v.fitness) },
                    ]} />
                )}
              </Panel>
            </>
          )}
        </Card>

        <Card title={t("Process model with data quality")} sub={t("Designer models coloured by the latest run")}>
          <Panel q={models} what={t("the process models")} isEmpty={(d) => d.length === 0} empty={{ heading: t("No process model yet"), body: t("Create a model in the designer, or export the reference model below.") }}>
            {(list) => (
              <>
                <div className="mx-row-acts">
                  <Field label={t("Model")}><Select value={model?.id ?? ""} onChange={(e) => { setPick(e.target.value); setName(null); setStatus(null); }} options={list.map((m) => ({ value: m.id, label: m.name }))} /></Field>
                  <Field label={t("Name")}><Input value={name ?? model?.name ?? ""} onChange={(e) => setName(e.target.value)} /></Field>
                  <Field label={t("Status")}><Select value={status ?? model?.status ?? "draft"} onChange={(e) => setStatus(e.target.value)} options={STATUSES.map((s) => ({ value: s, label: s }))} /></Field>
                  <Button variant="secondary" onClick={() => void save()} disabled={saving} title={t("Save the name and status of this model")}>{t("Save the model")}</Button>
                </div>
                {!version ? <p className="mx-muted">{t("No run has been analysed yet, so the model has no overlay.")}</p> : (
                  <Panel q={overlay} what={t("the overlay")} isEmpty={(o) => Object.keys(o.l4).length === 0} empty={{ heading: t("The latest run touches no step of this model") }}>
                    {(o) => (
                      <DataTable id="process-overlay" label={t("Steps of the model")} rows={Object.entries(o.l4).map(([id, v]) => ({ id, ...v }))} rowKey={(r) => r.id}
                        columns={[
                          { key: "s", label: t("Step"), sort: (r) => r.id, render: (r) => <Code code={r.id} description={t("Process step {id}", { id: r.id })} /> },
                          { key: "q", label: t("Data quality"), render: (r) => <Badge tone={TONE[r.step_status]}>{STATUS_TEXT()[r.step_status]}</Badge> },
                          { key: "v", label: t("Variants"), align: "end", render: (r) => num(r.variants) },
                        ]} />
                    )}
                  </Panel>
                )}
              </>
            )}
          </Panel>
        </Card>

        <Card title={t("Mining")} sub={t("Patterns found across the last 30 days")}>
          <Panel q={mining} what={t("the mining summary")}>
            {(m) => <dl className="mx-tiles"><StatTile label={t("Patterns")} value={num(m.total_patterns)} note={t("Patterns mining has found")} /><StatTile label={t("New anomalies")} value={num(m.new_anomalies)} note={t("Anomalies not seen before")} /><StatTile label={t("Coverage")} value={`${Math.round(m.coverage_pct)}%`} note={t("Share of records mining has read")} /></dl>}
          </Panel>
        </Card>

        <Card title={t("Exports")} sub={t("Take the model into PowerPoint or Signavio")}>
          <div className="mx-row-acts">
            {links.map((l) => <Button key={l.id} variant="secondary" href={l.url} title={l.note}>{l.label}</Button>)}
          </div>
        </Card>
      </div>
    </>
  );
}
