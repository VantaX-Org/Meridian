"use client";

/** The readiness view of a wave: object, organisational unit or process rows with open work and an exit date, and the exit date over time. */
import { formatInt, formatPct } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { useCan, roleReason } from "@/lib/permissions";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { refreshReadiness, type Dimension, type ReadinessItem } from "@/lib/api/v2/readiness-forecast";
import { errorSentence } from "@/lib/api/v2/client";
import { Badge, Button, Chip, DataTable, EmptyState, FieldChip, useToast, type Column } from "@/ui/kit";
import { Gate, humanize, useHref, when } from "./common";
import { exitText } from "./ForecastSheet";
import { statusText, statusTone } from "./forecastText";
import { invalidateLoad, useReadiness, useReadinessHistory } from "./hooks";
import "./w4.css";

export const dimLabel = (d: Dimension): string => (d === "object" ? t("Object") : d === "org_unit" ? t("Organisational unit") : t("Process"));

/** The exit date as a position between the first and last date in view, with the deadline as a rule. */
export function ExitTrend({ waveId, deadline }: { waveId: string; deadline: string | null }) {
  const q = useReadinessHistory(waveId);
  const pts = (q.data?.items ?? []).filter((p) => p.exit_p50);
  const days = [...pts.map((p) => Date.parse(p.exit_p50 as string)), ...(deadline ? [Date.parse(deadline)] : [])];
  const lo = Math.min(...days), span = Math.max(Math.max(...days) - lo, 86_400_000);
  const at = (d: string) => `${Math.round(((Date.parse(d) - lo) / span) * 100)}%`;
  return (
    <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the exit date history")}>
      {pts.length ? (
        <>
          <p className="mx-muted">{deadline ? t("Forecast exit date by day. The red line is the deadline, {date}.", { date: when(deadline) }) : t("Forecast exit date by day.")}</p>
          <ol className="w4-tl" aria-label={t("Forecast exit date by day")}>
            {pts.map((p) => (
              <li key={p.taken_on}><span>{when(p.taken_on)}</span>
                <span className="w4-track" title={`${when(p.taken_on)}: ${when(p.exit_p50)}`}>
                  <span className="w4-bar" style={{ "--w4-from": at(p.exit_p50 as string), "--w4-len": "6px" } as React.CSSProperties} />
                  {deadline ? <span className="w4-end" style={{ "--w4-end": at(deadline) } as React.CSSProperties} /> : null}
                </span>
                <span className="mx-muted">{when(p.exit_p50)}</span>
              </li>
            ))}
          </ol>
        </>
      ) : <p className="mx-muted">{t("No exit date has been forecast yet.")}</p>}
    </Gate>
  );
}

const DIMS: Dimension[] = ["object", "org_unit", "process"];
export function DimSwitch({ value, onChange }: { value: Dimension; onChange: (d: Dimension) => void }) {
  return <div className="mx-links" role="group" aria-label={t("Group the rows by")}>{DIMS.map((d) => <Chip key={d} selected={value === d} onClick={() => onChange(d)}>{dimLabel(d)}</Chip>)}</div>;
}

/** The three columns the readiness adds to a row: what is open, the exit date and the status. */
export function readinessColumns<T>(of: (row: T) => ReadinessItem | undefined, open: (i: ReadinessItem) => void): Column<T>[] {
  return [
    { key: "rd", label: t("Readiness"), align: "end", sort: (r) => of(r)?.score ?? -1, render: (r) => { const i = of(r); return !i || i.score === null ? t("n/a") : formatPct(i.score); } },
    { key: "op", label: t("Open"), render: (r) => { const i = of(r); return i ? t("{a} rule, {b} decision, {c} load", { a: formatInt(i.open_rule), b: formatInt(i.open_decision), c: formatInt(i.open_load) }) : ""; } },
    { key: "ex", label: t("Exit date"), render: (r) => exitText(of(r)?.forecast ?? null) },
    { key: "st", label: t("Status"), render: (r) => { const i = of(r); return i?.forecast ? <Button variant="ghost" title={t("Open the forecast")} onClick={() => open(i)}><Badge tone={statusTone(i.forecast.status)}>{statusText(i.forecast.status, i.forecast.deadline_stage)}</Badge></Button> : t("n/a"); } },
  ];
}

/** Rows of one dimension. `empty` is what a wave without a snapshot shows; the Refresh action sits in it. */
export function ReadinessRows({ waveId, dim, onOpen }: { waveId: string; dim: Dimension; onOpen: (i: ReadinessItem) => void }) {
  const q = useReadiness(waveId, dim);
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const href = useHref();
  const refresh = useMutation({ mutationFn: () => refreshReadiness(waveId), onSuccess: () => { toast(t("The readiness snapshot was started."), "info"); invalidateLoad(qc); }, onError: (e) => toast(errorSentence(e, t("The snapshot could not be started.")), "bad") });
  const r = q.data;
  return (
    <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the readiness")}>
      {r === null ? (
        <EmptyState heading={t("No readiness snapshot yet")} body={t("A snapshot is taken each night, or when you ask for one.")}
          action={<Button variant="primary" disabled={!can("analyse") || refresh.isPending} title={can("analyse") ? undefined : roleReason("analyse")} onClick={() => refresh.mutate()}>{t("Refresh")}</Button>} />
      ) : r ? (
        <>
          {r.deadline ? null : <p className="w4-notice" role="note">{t("No mock is planned yet.")} <a href={href("/load/plan")}>{t("Plan the next mock to see who will miss it")}</a></p>}
          <DataTable<ReadinessItem> label={dimLabel(dim)} rows={r.items} rowKey={(i) => `${i.ref}|${i.module}`} columns={[
            { key: "o", label: dimLabel(dim), render: (i) => (i.module && dim === "object" ? <FieldChip code={i.module} description={i.label ? humanize(i.label) : humanize(i.module)} /> : i.label) },
            ...readinessColumns<ReadinessItem>((i) => i, onOpen),
          ]} />
        </>
      ) : null}
    </Gate>
  );
}
