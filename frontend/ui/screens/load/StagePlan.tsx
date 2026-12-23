"use client";

/** The stage plan of the wave in the Plan screen: when each mock, the dress rehearsal and the cutover are planned, and when each really started and ended. */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { roleReason, useCan } from "@/lib/permissions";
import { errorSentence } from "@/lib/api/v2/client";
import { t } from "@/lib/v2/i18n";
import { putStagePlan, type StagePlanInput, type StagePlanRow } from "@/lib/api/v2/readiness-forecast";
import { Button, Card, EmptyState, Field, Input, Select, useToast } from "@/ui/kit";
import { Gate, when } from "./common";
import { stageName } from "./forecastText";
import { invalidateLoad, useStagePlan, useWaves } from "./hooks";

/** An ISO instant as the value of a datetime-local input, in the viewer's zone. */
const local = (iso: string | null): string => { if (!iso) return ""; const d = new Date(iso); return Number.isNaN(d.getTime()) ? "" : new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16); };
const iso = (v: string): string | null => (v ? new Date(v).toISOString() : null);

function Row({ waveId, row, may }: { waveId: string; row: StagePlanRow; may: boolean }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [f, setF] = useState({ start: local(row.planned_start), end: local(row.planned_end), post: row.posting_date ?? "", par: String(row.parallel_loads), note: row.note ?? "" });
  const [err, setErr] = useState("");
  const bad = !!f.start && !!f.end && new Date(f.end) <= new Date(f.start);
  const body = (): StagePlanInput => ({ planned_start: iso(f.start), planned_end: iso(f.end), posting_date: f.post || null, parallel_loads: Math.max(0, Math.floor(Number(f.par) || 0)), note: f.note || null });
  const save = useMutation({ mutationFn: () => putStagePlan(waveId, row.stage, body()), onSuccess: () => { setErr(""); toast(t("The stage plan was saved."), "good"); invalidateLoad(qc); }, onError: (e) => setErr(errorSentence(e, t("The stage plan could not be saved."))) });
  const name = stageName(row.stage);
  const dis = !may;
  return (
    <fieldset className="mx-col" aria-label={name}>
      <legend className="mx-card-t">{name}</legend>
      <div className="mx-links">
        <Field label={t("Planned start")}><Input type="datetime-local" disabled={dis} value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} /></Field>
        <Field label={t("Planned end")} error={bad ? t("The end must be after the start.") : err || undefined}><Input type="datetime-local" disabled={dis} value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} /></Field>
        <Field label={t("Posting date")}><Input type="date" disabled={dis} value={f.post} onChange={(e) => setF({ ...f, post: e.target.value })} /></Field>
        <Field label={t("Parallel loads")} hint={t("0 means no limit")}><Input inputMode="numeric" disabled={dis} value={f.par} onChange={(e) => setF({ ...f, par: e.target.value })} /></Field>
        <Field label={t("Note")}><Input disabled={dis} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></Field>
      </div>
      <p className="mx-muted">{row.actual_start ? t("Entered {a}{b}", { a: when(row.actual_start), b: row.actual_end ? t(", left {d}", { d: when(row.actual_end) }) : "" }) : t("Not entered yet")}</p>
      <div className="mx-actions"><Button variant="secondary" disabled={dis || bad || save.isPending} title={dis ? roleReason("manage_settings") : bad ? t("The end must be after the start.") : save.isPending ? t("Working…") : undefined} onClick={() => save.mutate()}>{t("Save {stage}", { stage: name })}</Button></div>
    </fieldset>
  );
}

export function StagePlan() {
  const waves = useWaves();
  const open = (waves.data ?? []).filter((w) => !w.signed_off_at);
  const [pick, setPick] = useState("");
  const waveId = pick || open[0]?.id || "";
  const can = useCan();
  const q = useStagePlan(waveId);
  return (
    <Card title={t("Stage plan")} sub={t("When each stage is planned, and when it really started")}
      action={open.length > 1 ? <Select aria-label={t("Wave")} value={waveId} onChange={(e) => setPick(e.target.value)} options={open.map((w) => ({ value: w.id, label: w.name }))} /> : undefined}>
      <Gate loading={waves.isLoading || (!!waveId && q.isLoading)} error={waves.isError || q.isError} retry={() => { void waves.refetch(); void q.refetch(); }} what={t("the stage plan")}>
        {!waveId ? <EmptyState heading={t("No wave to plan")} body={t("A stage plan belongs to a wave. Plan a wave first.")} /> : (
          <div className="mx-col">{(q.data?.items ?? []).map((r) => <Row key={`${waveId}|${r.stage}`} waveId={waveId} row={r} may={can("manage_settings")} />)}</div>
        )}
      </Gate>
    </Card>
  );
}
