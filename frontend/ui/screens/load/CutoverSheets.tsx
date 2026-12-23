"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { errorSentence } from "@/lib/api/v2/client";
import { t } from "@/lib/v2/i18n";
import { addTiming, createStep, cycleOf, patchStep, STEP_KINDS, simulate, type Overrides, type Simulation, type Step, type StepBody } from "@/lib/api/v2/cutover";
import { STAGES, type Stage } from "@/lib/api/v2/readiness-forecast";
import { Button, Chip, Field, Input, Select, Sheet, Toggle, useToast } from "@/ui/kit";
import { stageName } from "./forecastText";
import { kindText } from "./cutoverText";
import { invalidateLoad } from "./hooks";

/** Add or edit one runbook step. A dependency loop is refused by the server and named here. */
export function StepSheet({ waveId, step, steps, onClose }: { waveId: string; step: Step | "new" | null; steps: Step[]; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const cur = step && step !== "new" ? step : null;
  const [f, setF] = useState<StepBody>(() => ({ name: cur?.name ?? "", kind: cur?.kind ?? "manual", module: cur?.module ?? null, owner_label: cur?.owner_label ?? null, depends_on: cur?.depends_on ?? [], fixed_minutes: cur?.fixed_minutes ?? null, scales_with: cur?.scales_with ?? "none", in_window: cur?.in_window ?? true }));
  const [err, setErr] = useState("");
  const save = useMutation({
    mutationFn: () => (cur ? patchStep(cur.id, f) : createStep(waveId, f)),
    onSuccess: () => { invalidateLoad(qc); toast(t("The step was saved."), "good"); onClose(); },
    onError: (e) => { const c = cycleOf(e); setErr(c ? t("These steps depend on each other: {steps}.", { steps: c.join(", ") }) : errorSentence(e, t("The step could not be saved."))); },
  });
  const ok = f.name.trim().length > 0;
  return (
    <Sheet open={!!step} onClose={onClose} label={cur ? t("Edit step") : t("Add a step")} closeLabel={t("Close")}>
      <div className="mx-col">
        <h2 className="mx-card-t">{cur ? t("Edit step") : t("Add a step")}</h2>
        <Field label={t("Step name")}><Input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <Field label={t("Kind")}><Select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value as StepBody["kind"] })} options={STEP_KINDS.map((k) => ({ value: k, label: kindText(k) }))} /></Field>
        <Field label={t("Owner")}><Input value={f.owner_label ?? ""} onChange={(e) => setF({ ...f, owner_label: e.target.value || null })} /></Field>
        <Field label={t("Planned minutes")} hint={t("Used until the step has been rehearsed.")}><Input inputMode="decimal" value={f.fixed_minutes ?? ""} onChange={(e) => setF({ ...f, fixed_minutes: e.target.value === "" ? null : Number(e.target.value) })} /></Field>
        <Field label={t("Duration grows with")}><Select value={f.scales_with} onChange={(e) => setF({ ...f, scales_with: e.target.value as StepBody["scales_with"] })} options={[{ value: "none", label: t("Nothing, it takes as long as it takes") }, { value: "records", label: t("The number of records") }]} /></Field>
        <Toggle label={t("Inside the downtime window")} checked={f.in_window} onChange={(v) => setF({ ...f, in_window: v })} />
        <Field label={t("Waits for")} error={err || undefined}>
          <span className="mx-links">{steps.filter((s) => s.id !== cur?.id).map((s) => <Chip key={s.id} selected={f.depends_on.includes(s.id)} onClick={() => setF({ ...f, depends_on: f.depends_on.includes(s.id) ? f.depends_on.filter((x) => x !== s.id) : [...f.depends_on, s.id] })}>{s.name}</Chip>)}</span>
        </Field>
        <div className="mx-actions"><Button variant="primary" disabled={!ok || save.isPending} title={!ok ? t("Enter a step name.") : save.isPending ? t("Working…") : undefined} onClick={() => { setErr(""); save.mutate(); }}>{t("Save step")}</Button></div>
      </div>
    </Sheet>
  );
}

/** Enter a rehearsal timing by hand, for a step Meridian cannot time. */
export function TimingSheet({ step, onClose }: { step: Step | null; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [f, setF] = useState({ stage: "mock1" as Stage, start: "", end: "", ok: true, note: "" });
  const bad = !!f.start && !!f.end && new Date(f.end) < new Date(f.start);
  const [err, setErr] = useState("");
  const save = useMutation({
    mutationFn: () => addTiming((step as Step).id, { stage: f.stage, started_at: new Date(f.start).toISOString(), finished_at: new Date(f.end).toISOString(), ok: f.ok, note: f.note || null }),
    onSuccess: () => { invalidateLoad(qc); toast(t("The timing was saved."), "good"); onClose(); },
    onError: (e) => setErr(errorSentence(e, t("The timing could not be saved."))),
  });
  const ok = !!f.start && !!f.end && !bad;
  return (
    <Sheet open={!!step} onClose={onClose} label={t("Enter a timing")} closeLabel={t("Close")}>
      <div className="mx-col">
        <h2 className="mx-card-t">{step ? t("Timing for {step}", { step: step.name }) : ""}</h2>
        <Field label={t("Stage")}><Select value={f.stage} onChange={(e) => setF({ ...f, stage: e.target.value as Stage })} options={STAGES.map((s) => ({ value: s, label: stageName(s) }))} /></Field>
        <Field label={t("Started")}><Input type="datetime-local" value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} /></Field>
        <Field label={t("Finished")} error={bad ? t("The finish is before the start.") : err || undefined}><Input type="datetime-local" value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} /></Field>
        <Toggle label={t("It worked")} checked={f.ok} onChange={(v) => setF({ ...f, ok: v })} />
        <Field label={t("Note")}><Input value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></Field>
        <div className="mx-actions"><Button variant="primary" disabled={!ok || save.isPending} title={!ok ? t("Enter both times, the finish after the start.") : save.isPending ? t("Working…") : undefined} onClick={() => save.mutate()}>{t("Save timing")}</Button></div>
      </div>
    </Sheet>
  );
}

/** Try a change: parallel loads, one step's duration, or a step left out. The result replaces the strip and timeline until closed. */
export function TrySheet({ waveId, steps, open, onClose, onResult, canSave }: { waveId: string; steps: Step[]; open: boolean; onClose: () => void; onResult: (s: Simulation, saved: boolean) => void; canSave: boolean }) {
  const toast = useToast();
  const [par, setPar] = useState("");
  const [stepId, setStepId] = useState("");
  const [minutes, setMinutes] = useState("");
  const [out, setOut] = useState<string[]>([]);
  const body = (): Overrides => ({
    ...(par !== "" ? { parallel_loads: Math.max(0, Math.floor(Number(par) || 0)) } : {}),
    ...(stepId && minutes !== "" ? { durations: { [stepId]: Math.round(Number(minutes) * 60) } } : {}),
    ...(out.length ? { exclude: out } : {}),
  });
  const run = useMutation({
    mutationFn: (save: boolean) => simulate(waveId, body(), save).then((r) => [r, save] as const),
    onSuccess: ([r, save]) => { onResult(r, save); toast(save ? t("The simulation was saved.") : t("This is a trial. Nothing is saved until you save it."), save ? "good" : "info"); onClose(); },
    onError: (e) => toast(errorSentence(e, t("The change could not be tried.")), "bad"),
  });
  return (
    <Sheet open={open} onClose={onClose} label={t("Try a change")} closeLabel={t("Close")}>
      <div className="mx-col">
        <h2 className="mx-card-t">{t("Try a change")}</h2>
        <Field label={t("Loads at the same time")} hint={t("0 means no limit")}><Input inputMode="numeric" value={par} onChange={(e) => setPar(e.target.value)} /></Field>
        <Field label={t("Change the duration of")}><Select value={stepId} onChange={(e) => setStepId(e.target.value)} options={[{ value: "", label: t("No step") }, ...steps.map((s) => ({ value: s.id, label: s.name }))]} /></Field>
        <Field label={t("New duration in minutes")}><Input inputMode="decimal" disabled={!stepId} value={minutes} onChange={(e) => setMinutes(e.target.value)} /></Field>
        <Field label={t("Leave out")}><span className="mx-links">{steps.map((s) => <Chip key={s.id} selected={out.includes(s.id)} onClick={() => setOut(out.includes(s.id) ? out.filter((x) => x !== s.id) : [...out, s.id])}>{s.name}</Chip>)}</span></Field>
        <div className="mx-actions">
          <Button variant="primary" disabled={run.isPending} title={run.isPending ? t("Working…") : undefined} onClick={() => run.mutate(false)}>{t("Try it")}</Button>
          <Button variant="secondary" disabled={!canSave || run.isPending} title={canSave ? undefined : t("Your role cannot change settings.")} onClick={() => run.mutate(true)}>{t("Try and save")}</Button>
        </div>
      </div>
    </Sheet>
  );
}
