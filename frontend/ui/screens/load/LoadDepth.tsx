"use client";

/** Design D Load depth: the six clean-cycle steps, the load files, the workbook check, dry run, approval, realignment and a 70/85 ruler per object. */
import { formatDate } from "@/lib/format";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { getCycle, type CycleStepId } from "@/lib/api/v2/depth-d";
import { acceptReconciliation, decideLoad, exportDryRunReport, exportLoadFiles, exportReconciliation, getLoadApproval, getLoadEvents, getMigrationRuns } from "@/lib/api/v2/migration";
import { getScoreHistory } from "@/lib/api/v2/score";
import { errorSentence } from "@/lib/api/v2/client";
import { roleReason, useCan } from "@/lib/permissions";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Button, Card, DataTable, EmptyState, ErrorState, ExportMenu, ScoreRuler, Skeleton, useToast, type RulerMark } from "@/ui/kit";
import { humanize, useHref } from "./common";
import { useLoadPlan, useRecon } from "./hooks";
import { TargetWorkbook } from "./RunExtras";

const STEP_LABEL: Record<CycleStepId, () => string> = {
  pull: () => t("Pull"), export: () => t("Export to Excel"), fix: () => t("Fix"),
  import: () => t("Import"), rescore: () => t("Re-score"), load: () => t("Load"),
};
const when = (iso: string | null) => (iso ? formatDate(iso, "date") : "");

function CycleCards() {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["ui", "load", fx, "cycle"], queryFn: getCycle });
  if (q.isLoading) return <Skeleton lines={2} label={t("Loading the clean cycle")} />;
  if (q.isError || !q.data) return <ErrorState heading={t("The clean cycle could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const c = q.data;
  return (
    <>
      <ol className="mx-ld-cycle" aria-label={t("The six steps of the clean cycle")}>
        {c.steps.map((s, i) => (
          <li key={s.step} data-state={s.state}>
            <span className="mx-num">{i + 1}</span>
            <strong>{STEP_LABEL[s.step]()}</strong>
            <span className="mx-muted">
              {s.state === "done" ? t("Done") : s.state === "current" ? t("You are here") : t("Waiting")}
              {s.at ? ` ${when(s.at)}` : s.step === "export" && s.state === "done" ? ` ${t("(inferred from the import)")}` : ""}
            </span>
          </li>
        ))}
      </ol>
      <p className="mx-muted">{t("{a} of {b} flagged records fixed.", { a: c.fixed, b: c.fixed + c.to_fix })}</p>
    </>
  );
}

function Rulers() {
  const fx = useFixture();
  const plan = useLoadPlan();
  const hist = useQuery({ queryKey: ["ui", "load", fx, "score-history"], queryFn: getScoreHistory });
  if (hist.isLoading || plan.isLoading) return <Skeleton lines={3} label={t("Loading the object scores")} />;
  const mods = hist.data?.modules ?? {};
  const label = new Map((plan.data?.objects ?? []).map((o) => [o.module, o.label || humanize(o.module)]));
  const marks: RulerMark[] = Object.entries(mods).flatMap(([m, series]) => {
    const last = series[series.length - 1];
    return last ? [{ id: m, label: `${label.get(m) ?? humanize(m)} ${last.composite.toFixed(1)}`, shown: last.composite }] : [];
  });
  if (hist.isError || marks.length === 0) return <EmptyState heading={t("No object is scored yet")} body={t("Analyse an object to see where it stands against the 70 and 85 gates.")} />;
  const labels = { atRisk: t("At risk"), go: t("Go"), cap70: t("Cap at 70"), cap85: t("Cap at 85"), measured: (n: number) => t("Measured {n}", { n }) };
  return <ScoreRuler marks={marks} from={50} labels={labels} ariaLabel={t("Each object against the 70 and 85 gates")} zones={{ noGo: t("No-go"), atRisk: t("At risk"), go: t("Go") }} />;
}

export function LoadDepth() {
  useInterfaceLang();
  const fx = useFixture();
  const can = useCan();
  const toast = useToast();
  const qc = useQueryClient();
  const href = useHref();
  const runs = useQuery({ queryKey: ["ui", "load", fx, "runs"], queryFn: getMigrationRuns });
  const events = useQuery({ queryKey: ["ui", "load", fx, "events"], queryFn: getLoadEvents });
  const run = (runs.data?.runs ?? []).find((r) => r.status !== "failed" && r.completed_at) ?? null;
  const id = run?.id ?? "";
  const approval = useQuery({ queryKey: ["ui", "load", fx, "approval", id], queryFn: () => getLoadApproval(id), enabled: !!id });
  const recon = useRecon(id);
  const refresh = () => qc.invalidateQueries({ queryKey: ["ui", "load"] });
  const decide = useMutation({
    mutationFn: (d: "approved" | "rejected") => decideLoad(id, d),
    onSuccess: () => { toast(t("Decision saved"), "good"); void refresh(); },
    onError: (e) => toast(errorSentence(e, t("The decision could not be saved")), "bad"),
  });
  const accept = useMutation({
    mutationFn: () => acceptReconciliation(id),
    onSuccess: () => { toast(t("Differences accepted"), "good"); void refresh(); },
    onError: (e) => toast(errorSentence(e, t("The differences could not be accepted")), "bad"),
  });
  const noRun = <EmptyState heading={t("No finished run yet")} body={t("Analyse an object first. The load files, approval and realignment come from a finished run.")} />;
  const approveWhy = can("approve") ? undefined : roleReason("approve");
  const a = approval.data;
  const rs = recon.data?.status === "done" ? recon.data : null;
  const expected = rs?.summary.expected_differences ?? 0;
  const dry = run?.mode === "s4_dry_run";
  return (
    <>
      <Card title={t("The clean cycle")} sub={t("Pull, fix in Excel, import, re-score, load")}><CycleCards /></Card>
      <Card title={t("Each object against the gates")} sub={t("Latest score per object")}><Rulers /></Card>
      <Card title={t("Load files")} sub={run ? t("Built from run {id}", { id: run.id.slice(0, 8) }) : undefined}>
        {runs.isLoading ? <Skeleton lines={2} label={t("Loading the runs")} /> : !run ? noRun : (
          <>
            <div className="mx-ld-actions">
              <ExportMenu label={t("Build and download")} formats={[{ id: "xlsx", label: t("Excel workbook") }, { id: "csv", label: t("CSV files in a zip") }]} onExport={(f) => exportLoadFiles(id, f as "xlsx" | "csv")} />
              <ExportMenu label={t("Dry-run report")} disabled={!dry} tip={dry ? undefined : t("Run the dry run first.")} formats={[{ id: "xlsx", label: t("Excel workbook") }, { id: "pdf", label: t("PDF") }]} onExport={(f) => exportDryRunReport(id, f as "xlsx" | "pdf")} />
              {!dry ? <span className="mx-muted">{t("The dry-run report exists only for an S/4 dry run.")}</span> : null}
            </div>
            {(events.data?.items ?? []).length === 0 ? <EmptyState heading={t("Nothing built yet")} body={t("Each file you build is listed here with who built it.")} /> : (
              <DataTable label={t("Load files built")} rows={events.data?.items.slice(0, 8) ?? []} rowKey={(e) => e.id} columns={[
                { key: "file", label: t("File"), render: (e) => e.filename },
                { key: "n", label: t("Records"), render: (e) => e.record_count },
                { key: "by", label: t("Built by"), render: (e) => e.exported_by_label ?? "" },
                { key: "at", label: t("On"), render: (e) => when(e.exported_at) },
              ]} />
            )}
          </>
        )}
      </Card>
      <Card title={t("Check a target workbook")} sub={t("Read the new system's workbook against the run. Nothing is stored.")}>
        {run ? <TargetWorkbook versionId={run.source_version_id} /> : noRun}
      </Card>
      <Card title={t("Approval before the write")} sub={t("A second person approves each load")}>
        {!run ? noRun : approval.isLoading ? <Skeleton lines={2} label={t("Loading the approval")} /> : (
          <>
            <p>{!a || !a.prepared_by_label ? t("Nobody has prepared this load yet.") : a.decision ? t("{who} {d} this load.", { who: a.decided_by_label ?? "", d: a.decision === "approved" ? t("approved") : t("rejected") }) : t("{who} prepared this load. It waits for a second person.", { who: a.prepared_by_label })}</p>
            <div className="mx-ld-actions">
              <Button onClick={() => decide.mutate("approved")} disabled={!can("approve") || !!a?.decision || !a?.prepared_by_label || decide.isPending} title={approveWhy ?? t("Approve this load so it can be written")}>{t("Approve")}</Button>
              <Button variant="secondary" onClick={() => decide.mutate("rejected")} disabled={!can("approve") || !!a?.decision || !a?.prepared_by_label || decide.isPending} title={approveWhy ?? t("Reject this load")}>{t("Reject")}</Button>
              <Button variant="ghost" href={href(`/load/runs/${id}`)} title={t("Open the run to see what the load changes")}>{t("See the changes")}</Button>
            </div>
          </>
        )}
      </Card>
      <Card title={t("Realignment")} sub={t("What the target changed on write")}>
        {!run ? noRun : !rs ? <EmptyState heading={t("No reconciliation yet")} body={t("Extract the target after the load, then compare it with what was sent.")} /> : (
          <>
            <p>{t("{a} expected differences, {b} real differences.", { a: expected, b: rs.summary.real_differences ?? 0 })}</p>
            <div className="mx-ld-actions">
              <ExportMenu label={t("Realignment file")} formats={[{ id: "xlsx", label: t("Excel workbook") }]} onExport={() => exportReconciliation(id)} />
              <Button onClick={() => accept.mutate()} disabled={!can("approve") || expected === 0 || accept.isPending} title={approveWhy ?? (expected === 0 ? t("No expected differences to accept") : t("Accept the differences the target made on purpose"))}>{t("Accept the {n} differences", { n: expected })}</Button>
            </div>
          </>
        )}
      </Card>
    </>
  );
}
