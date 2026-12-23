"use client";

/** The cutover runbook of a wave: the steps, what each took in the rehearsals, the predicted duration against the window and the critical path. Nothing here runs a step on SAP. */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { roleReason, useCan } from "@/lib/permissions";
import { errorSentence } from "@/lib/api/v2/client";
import { t } from "@/lib/v2/i18n";
import { downloadRunbook, removeStep, seedSteps, type SimStep, type Simulation, type Step } from "@/lib/api/v2/cutover";
import { formatPct } from "@/lib/format";
import { Badge, Button, Card, Confirm, DataTable, EmptyState, ExportMenu, FieldChip, StatTile, useToast } from "@/ui/kit";
import { Gate, humanize, useHref } from "./common";
import { stageName } from "./forecastText";
import { kindText, span, verdictText, verdictTone } from "./cutoverText";
import { StepSheet, TimingSheet, TrySheet } from "./CutoverSheets";
import { invalidateLoad, useSimulation, useSteps } from "./hooks";
import { STAGES } from "@/lib/api/v2/readiness-forecast";
import "./w4.css";

function Timeline({ sim }: { sim: Simulation }) {
  const end = Math.max(sim.window_seconds ?? 0, ...sim.steps.map((s) => s.end_offset ?? 0), 1);
  const pos = (n: number) => `${(n / end) * 100}%`;
  return (
    <ol className="w4-tl" aria-label={t("Timeline of the cutover")}>
      {sim.steps.map((s) => (
        <li key={s.step_id}><span>{s.name}{s.critical ? ` (${t("critical")})` : ""}</span>
          <span className="w4-track" title={`${span(s.start_offset)} - ${span(s.end_offset)}`}>
            {s.p50 === null ? null : <span className="w4-bar" data-critical={s.critical} style={{ "--w4-from": pos(s.start_offset ?? 0), "--w4-len": pos(s.p50) } as React.CSSProperties} />}
            {sim.window_seconds ? <span className="w4-end" style={{ "--w4-end": pos(sim.window_seconds) } as React.CSSProperties} /> : null}
          </span>
        </li>
      ))}
    </ol>
  );
}

/** The server words the basis ("rehearsal median and band", "planned, not measured", "override", "unknown"); the stage is the simulation's. */
const basisText = (s: SimStep | undefined, stage: string | null | undefined): string => (!s || s.basis === "unknown" ? t("Not rehearsed") : s.basis.startsWith("planned") ? t("Planned, not measured") : s.basis === "override" ? t("What-if value") : t("Measured in {stage}", { stage: stageName(stage) }));

export function Cutover({ waveId }: { waveId: string }) {
  const q = useSteps(waveId);
  const items = q.data?.items ?? [];
  const sim = useSimulation(waveId, items.length > 0);
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const href = useHref();
  const [edit, setEdit] = useState<Step | "new" | null>(null);
  const [timing, setTiming] = useState<Step | null>(null);
  const [drop, setDrop] = useState<Step | null>(null);
  const [tryOpen, setTryOpen] = useState(false);
  const [trial, setTrial] = useState<{ sim: Simulation; saved: boolean } | null>(null);
  const seed = useMutation({ mutationFn: () => seedSteps(waveId), onSuccess: (r) => { invalidateLoad(qc); toast(t("{n} steps were added from the load order.", { n: r.added }), "good"); }, onError: (e) => toast(errorSentence(e, t("The runbook could not be built.")), "bad") });
  const del = useMutation({ mutationFn: (id: string) => removeStep(id), onSuccess: () => { invalidateLoad(qc); setDrop(null); }, onError: (e) => { setDrop(null); toast(errorSentence(e, t("The step could not be removed.")), "bad"); } });
  const manage = can("manage_settings");
  const shown: Simulation | null = trial?.sim ?? sim.data ?? null;
  const by = new Map((shown?.steps ?? []).map((s) => [s.step_id, s]));
  const mayEdit = manage ? undefined : roleReason("manage_settings");
  return (
    <Gate loading={q.isLoading || (items.length > 0 && sim.isLoading)} error={q.isError || sim.isError} retry={() => { void q.refetch(); void sim.refetch(); }} what={t("the cutover runbook")}>
      {!items.length ? (
        <EmptyState heading={t("No runbook yet")} body={t("The runbook is the technical sequence of the cutover, one step per object and action.")}
          action={<Button variant="primary" disabled={!manage || seed.isPending} title={mayEdit ?? (seed.isPending ? t("Working…") : undefined)} onClick={() => seed.mutate()}>{t("Build from the load order")}</Button>} />
      ) : (
        <div className="mx-col">
          {shown ? (
            <>
              <dl className="mx-tiles">
                <StatTile label={t("Predicted duration")} value={span(shown.duration_p50)} note={shown.duration_low !== null && shown.duration_high !== null ? t("{a} to {b}", { a: span(shown.duration_low), b: span(shown.duration_high) }) : undefined} />
                <StatTile label={t("Window")} value={shown.window_seconds ? span(shown.window_seconds) : t("Not planned")} note={shown.window_seconds ? undefined : t("Plan the cutover stage to set the window")} />
                <StatTile label={t("Gap")} value={shown.window_seconds && shown.gap_p50 !== null ? span(shown.gap_p50) : t("n/a")} note={shown.gap_high !== null && shown.window_seconds ? t("Up to {g} at the high end", { g: span(shown.gap_high) }) : undefined} />
                <StatTile label={t("Verdict")} value={<Badge tone={verdictTone(shown.verdict)}>{verdictText(shown.verdict)}</Badge>} note={trial ? (trial.saved ? t("Saved trial") : t("Trial, not saved")) : undefined} />
              </dl>
              {shown.verdict === "no_window" ? <p className="w4-notice" role="note"><a href={href("/load/plan")}>{t("Plan the cutover stage")}</a> {t("to compare the duration with a window.")}</p> : null}
              {shown.missing.length ? <p className="w4-notice" role="note">{t("These steps have no duration yet: {steps}.", { steps: shown.missing.map((m) => m.name).join(", ") })}</p> : null}
              {trial ? <div className="mx-actions"><Button variant="ghost" onClick={() => setTrial(null)}>{t("Back to the saved simulation")}</Button></div> : null}
            </>
          ) : null}
          <Card title={t("Runbook")} sub={t("{n} steps", { n: items.length })} action={<span className="w4-open">
            <Button variant="secondary" disabled={!manage} title={mayEdit} onClick={() => setEdit("new")}>{t("Add a step")}</Button>
            <Button variant="secondary" onClick={() => setTryOpen(true)}>{t("Try a change")}</Button>
            <ExportMenu label={t("Export runbook")} disabled={!can("export")} tip={can("export") ? undefined : roleReason("export")} formats={[{ id: "xlsx", label: t("Excel workbook") }, { id: "pdf", label: t("PDF report") }]} onExport={(f) => downloadRunbook(waveId, f as "xlsx" | "pdf")} />
          </span>}>
            <DataTable<Step> label={t("Runbook")} rows={items} rowKey={(s) => s.id} columns={[
              { key: "n", label: t("Step"), sort: (s) => s.seq, render: (s) => <span>{by.get(s.id)?.critical ? <Badge tone="info">{t("Critical")}</Badge> : null} {s.name} <span className="mx-muted">{kindText(s.kind)}</span></span> },
              { key: "o", label: t("Object"), render: (s) => (s.module ? <FieldChip code={s.module} description={humanize(s.module)} /> : "") },
              { key: "ow", label: t("Owner"), render: (s) => s.owner_label ?? "" },
              { key: "p", label: t("Predicted"), align: "end", render: (s) => { const x = by.get(s.id); return x?.p50 == null ? t("Not rehearsed") : x.low != null && x.high != null && x.low !== x.high ? t("{p} ({a} to {b})", { p: span(x.p50), a: span(x.low), b: span(x.high) }) : span(x.p50); } },
              { key: "st", label: t("Start and end"), render: (s) => { const x = by.get(s.id); return x?.start_offset == null ? "" : t("{a} to {b}", { a: span(x.start_offset), b: span(x.end_offset) }); } },
              { key: "sl", label: t("Slack"), align: "end", render: (s) => { const x = by.get(s.id); return x?.slack == null ? "" : span(x.slack); } },
              { key: "b", label: t("Basis"), render: (s) => basisText(by.get(s.id), shown?.basis_stage) },
              ...STAGES.map((g) => ({ key: g, label: stageName(g), align: "end" as const, render: (s: Step) => { const m = s.timings.find((x) => x.stage === g); return m ? `${span(m.seconds)}${m.ok === false ? ` (${t("failed")})` : ""}` : ""; } })),
              { key: "a", label: t("Actions"), render: (s) => (
                <span className="w4-open">
                  <Button variant="ghost" disabled={!manage} title={mayEdit} onClick={() => setEdit(s)}>{t("Edit")}</Button>
                  <Button variant="ghost" disabled={!can("apply")} title={can("apply") ? undefined : roleReason("apply")} onClick={() => setTiming(s)}>{t("Enter a timing")}</Button>
                  <Button variant="ghost" disabled={!manage} title={mayEdit} onClick={() => setDrop(s)}>{t("Remove")}</Button>
                </span>) },
            ]} />
          </Card>
          {shown && shown.steps.length ? <Card title={t("Timeline")} sub={t("The red line is the end of the window")}><Timeline sim={shown} /></Card> : null}
          {shown?.biggest.length ? (
            <Card title={t("Where an hour could be won")} sub={t("The largest steps on the critical path")}>
              <ul className="lb-list">{shown.biggest.map((b) => <li key={b.step_id}>{b.name}: {span(b.p50)} ({formatPct(b.share * 100)})</li>)}</ul>
            </Card>
          ) : null}
          {q.data?.stages.length ? <p className="mx-muted">{q.data.stages.map((s) => `${stageName(s.stage)}: ${t("{n} steps timed", { n: s.steps_timed })}`).join("; ")}</p> : null}
        </div>
      )}
      {edit ? <StepSheet key={edit === "new" ? "new" : edit.id} waveId={waveId} step={edit} steps={items} onClose={() => setEdit(null)} /> : null}
      <TimingSheet key={timing?.id ?? "none"} step={timing} onClose={() => setTiming(null)} />
      <TrySheet key={`try-${tryOpen}`} waveId={waveId} steps={items} open={tryOpen} onClose={() => setTryOpen(false)} canSave={manage} onResult={(r, saved) => setTrial({ sim: r, saved })} />
      <Confirm open={!!drop} danger title={t("Remove this step?")} confirmLabel={t("Remove")} cancelLabel={t("Cancel")} onCancel={() => setDrop(null)} onConfirm={() => drop && del.mutate(drop.id)}>{t("Its rehearsal timings are kept.")}</Confirm>
    </Gate>
  );
}
