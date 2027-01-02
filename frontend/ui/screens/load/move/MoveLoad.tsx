"use client";

import { formatInt } from "@/lib/format";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getSystemsExtended } from "@/lib/api/v2/runs";
import { ProductionRefusal } from "@/ui/screens/systems/ProductionWrites";
import { apiDetail, downloadCleansingLog, downloadErrors, moveKeys, RUN_DONE, runAction, startRun, usePlan, useRun, type RunCleansing, type Unfixable } from "@/lib/api/next/move";
import { labelText } from "@/lib/v2/labels";
import { t } from "@/lib/v2/i18n";
import { Button, Card, Confirm, DataTable, FieldChip, StatTile, type Column, ExportMenu } from "@/ui/kit";
import { WaveProgress } from "./charts";
import { LiveApprovalCard, useLiveGate } from "./LiveApproval";
import { displayKey } from "@/lib/v2/work";

interface Row { key: string; wave: number; entity: string; sent: number; ok: number; failed: number; error_rate: number }

const num = (n: number) => formatInt(n);

const cols = (): Column<Row>[] => [
  { key: "wave", label: t("Wave"), sort: (r) => r.wave },
  { key: "entity", label: t("Entity"), render: (r) => <FieldChip code={r.entity} />, sort: (r) => r.entity },
  { key: "sent", label: t("Sent"), align: "end", render: (r) => <span className="mx-num">{num(r.sent)}</span>, sort: (r) => r.sent },
  { key: "ok", label: t("Loaded"), align: "end", render: (r) => <span className="mx-num">{num(r.ok)}</span>, sort: (r) => r.ok },
  { key: "failed", label: t("Failed"), align: "end", render: (r) => <span className="mx-num">{num(r.failed)}</span>, sort: (r) => r.failed },
  { key: "error_rate", label: t("Error rate"), align: "end", render: (r) => <span className="mx-num">{`${Math.round(r.error_rate * 1000) / 10}%`}</span>, sort: (r) => r.error_rate },
];

const unfixCols = (): Column<Unfixable & { k: string }>[] => [
  { key: "rule", label: t("Rule"), render: (r) => <FieldChip code={r.rule} description={r.reason} />, sort: (r) => r.rule },
  { key: "field", label: t("Field"), render: (r) => <FieldChip code={r.field} /> },
  { key: "record_key", label: t("Record"), render: (r) => <span className="mx-num">{displayKey(r.record_key)}</span> },
  { key: "current_value", label: t("Value loaded"), render: (r) => r.current_value ?? t("empty") },
];

function RunCleansingCard({ c }: { c: RunCleansing }) {
  const fixed = Object.values(c.summary?.cells_fixed_per_rule ?? {}).reduce((a, n) => a + n, 0);
  const left = (c.unfixable ?? []).map((u, i) => ({ ...u, k: `${i}` }));
  return (
    <Card title={t("Cleaned in this run")} sub={t("Every rule fix was applied. Records that could not be fixed loaded with their current value.")}>
      <div className="mx-col">
        <dl className="mx-tiles">
          <StatTile label={t("Cells fixed")} value={num(fixed)} note={t("Values a rule fix changed in this run")} />
          <StatTile label={t("Could not be fixed")} value={num(left.length)} note={t("Records loaded with their current value")} />
        </dl>
        {left.length ? <DataTable columns={unfixCols()} rows={left.slice(0, 50)} rowKey={(r) => r.k} label={t("Could not be fixed")} /> : null}
      </div>
    </Card>
  );
}

/** Step 5: a dry run first, then the real load behind a confirm sheet. Progress is read from the run every 2 seconds. */
export function MoveLoad({ planId, runId, onRun, onBack, onNext }: { planId: string; runId: string | null; onRun: (id: string) => void; onBack: () => void; onNext: () => void }) {
  const qc = useQueryClient();
  const plan = usePlan(planId).data;
  const systems = useQuery({ queryKey: moveKeys.systems, queryFn: getSystemsExtended }).data ?? [];
  const run = useRun(runId);
  const r = run.data;
  const [ask, setAsk] = useState(false);
  const gate = useLiveGate(planId).reason;
  const start = useMutation({ mutationFn: (dry: boolean) => startRun(planId, dry), onSuccess: (x) => onRun(x.id) });
  const act = useMutation({ mutationFn: (a: "stop" | "resume" | "retry-failed") => runAction(runId as string, a), onSuccess: () => qc.invalidateQueries({ queryKey: moveKeys.run(runId) }) });

  const planned: Record<string, number> = {};
  plan?.waves.forEach((w) => w.steps.forEach((s) => { planned[s.entity] = s.rows + s.history_rows; }));
  const live0 = !!r && !RUN_DONE.includes(r.status);
  const rows: Row[] = live0 && r?.progress?.length ? r.progress.map((s) => ({ key: s.entity, wave: 0, ...s })) : (r?.waves ?? []).flatMap((w) => w.steps.map((s) => ({ key: `${w.wave}:${s.entity}`, wave: w.wave, ...s })));
  const failed = rows.reduce((a, x) => a + x.failed, 0);
  const done = !!r && RUN_DONE.includes(r.status);
  const live = !!r && !done;
  const dryOk = !!r && r.dry_run && r.status === "completed";
  const realOk = !!r && !r.dry_run && done;
  const stopping = r?.status === "stopping";
  const name = systems.find((x) => x.id === plan?.target)?.name ?? plan?.target ?? "";
  const err = start.error ?? act.error;

  return (
    <div className="mx-col">
      <Card title={r ? (r.dry_run ? t("Dry run") : t("Load into {name}", { name })) : t("Start with a dry run")} sub={r ? t("Status: {status}", { status: labelText(r.status) }) : t("A dry run checks every record against the rules, the required fields, the references and the metadata of {name}, and writes nothing. SuccessFactors has no check-only load, so only a real load into a test system shows that it accepts a record.", { name })}>
        <div className="mx-col">
          {r ? (
            <>
              {r.dry_run ? (
                <dl className="mx-tiles">
                  <StatTile label={t("Passed the checks")} value={num(rows.reduce((a, x) => a + x.ok, 0))} note={t("No error from the rules, required fields, references or target metadata")} />
                  <StatTile label={t("Failed a check")} value={num(failed)} note={t("Download the errors for the reason per record")} />
                  <StatTile label={t("Checked")} value={num(rows.reduce((a, x) => a + x.sent, 0))} note={t("Records the dry run went through; none was sent")} />
                </dl>
              ) : (
                <dl className="mx-tiles">
                  <StatTile label={t("Loaded")} value={num(rows.reduce((a, x) => a + x.ok, 0))} note={t("Records the target accepted")} />
                  <StatTile label={t("Failed")} value={num(failed)} note={t("Records the target rejected")} />
                  <StatTile label={t("Sent")} value={num(rows.reduce((a, x) => a + x.sent, 0))} note={t("Records sent to the target")} />
                </dl>
              )}
              <WaveProgress waves={r.waves} planned={planned} label={t("Progress by wave")} />
            </>
          ) : null}
          <div className="mx-actions">
            <Button onClick={onBack} disabled={live} title={live ? t("Wait for the load to finish, or stop it first.") : undefined}>{t("Back")}</Button>
            {!r || (done && !realOk && !dryOk) ? <Button variant="primary" disabled={start.isPending} title={start.isPending ? t("Working…") : undefined} onClick={() => start.mutate(true)}>{t("Run a dry run")}</Button> : null}
            {live ? <Button disabled={stopping || act.isPending} title={stopping ? t("Stopping after this batch") : act.isPending ? t("Working…") : undefined} onClick={() => act.mutate("stop")}>{stopping ? t("Stopping after this batch") : t("Stop")}</Button> : null}
            {done && r?.status !== "completed" ? <Button disabled={act.isPending} title={act.isPending ? t("Working…") : undefined} onClick={() => act.mutate("resume")}>{t("Resume")}</Button> : null}
            {done && failed > 0 ? <Button disabled={act.isPending} title={act.isPending ? t("Working…") : undefined} onClick={() => act.mutate("retry-failed")}>{t("Retry failed")}</Button> : null}
            {runId && plan?.mode === "cleansed" ? <ExportMenu label={t("Download cleansing log")} formats={[{ id: "csv", label: t("CSV") }]} onExport={() => downloadCleansingLog(runId)} /> : null}
            {failed > 0 && runId ? <ExportMenu label={t("Download errors")} formats={[{ id: "csv", label: t("CSV") }]} onExport={() => downloadErrors(runId)} /> : null}
            {realOk ? <Button variant="primary" onClick={onNext}>{t("Reconcile")}</Button> : null}
          </div>
          {err ? <p className="mx-field-e" role="alert">{apiDetail(err) ?? t("That did not work. Nothing was changed.")}</p> : null}
          <ProductionRefusal text={(err ? apiDetail(err) : null) ?? r?.reason} systemId={plan?.target} />
        </div>
      </Card>
      {rows.length ? <Card title={t("By entity")}><DataTable columns={cols()} rows={rows} rowKey={(x) => x.key} label={t("By entity")} /></Card> : null}
      {r?.cleansing ? <RunCleansingCard c={r.cleansing} /> : null}
      {dryOk ? <LiveApprovalCard planId={planId} /> : null}
      {dryOk ? (
        <Card title={t("Dry run finished")} sub={t("Nothing has been written yet. The checks cannot prove the target accepts every record; the next button writes real data.")}>
          <div className="mx-col">{gate ? <p className="mx-muted" role="status">{gate}</p> : null}<div className="mx-actions"><Button variant="primary" disabled={start.isPending || !!gate} title={gate ?? (start.isPending ? t("Working…") : undefined)} onClick={() => setAsk(true)}>{t("Load into {name}", { name })}</Button></div></div>
        </Card>
      ) : null}
      <Confirm
        open={ask}
        danger
        title={t("Load into {name}?", { name })}
        confirmLabel={t("Load into {name}", { name })}
        cancelLabel={t("Cancel")}
        onCancel={() => setAsk(false)}
        onConfirm={() => { setAsk(false); start.mutate(false); }}
      >
        <p>{t("This writes real data into {name}. You can stop the load, but rows already written stay there.", { name })}</p>
      </Confirm>
    </div>
  );
}
