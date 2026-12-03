"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { downloadCleaningWorkbook } from "@/lib/api/next/runs";
import { checkCleaned, checksOf, needsParent, uploadCleaned, uploadSentence } from "@/lib/api/v2/roundtrip";
import { validationOf } from "@/lib/api/v2/upload-checks";
import { postAcceptAll } from "@/lib/api/v2/work";
import { t } from "@/lib/v2/i18n";
import { useWorkGroups } from "@/lib/v2/object-queries";
import { Button, Card, Confirm, EmptyState, ExportMenu, ImportSheet, Skeleton, Stepper, useToast } from "@/ui/kit";
import { runPath } from "@/ui/screens/runs/util";
import type { ObjectRun } from "@/ui/screens/object/useObjectRun";
import { objectPath, useTabChat } from "./TabFrame";

type Step = "export" | "fix" | "import";
const STEPS: Step[] = ["export", "fix", "import"];
const stepLabel = (s: Step) => (s === "export" ? t("Export to Excel") : s === "fix" ? t("Fix") : t("Import"));

/**
 * The Flowboard clean stepper for one object: export the cleaning workbook, fix (auto-clean what Meridian can,
 * hand the rest to the business in Excel), then import the cleaned workbooks.
 */
export function Clean({ o, system, module }: { o: ObjectRun; system: string; module: string }) {
  const params = useSearchParams();
  const fx = useFixture();
  const raw = params.get("step");
  const step: Step = raw === "export" || raw === "import" ? raw : "fix";
  const n = STEPS.indexOf(step);
  const go = (s: Step) => withFixture(o.hrefWith(objectPath(system, module, "clean"), { step: s === "fix" ? null : s }), fx);
  const q = useWorkGroups(module, o.runId, !o.runsLoading);
  const groups = q.data ?? [];
  const auto = groups.reduce((a, g) => a + g.proposed, 0);
  const excel = groups.reduce((a, g) => a + Math.max(0, g.open - g.proposed), 0);
  useTabChat(system, module, "clean", o.label, [t("What can Meridian fix on its own?")], () => ({
    text: t("Meridian can fix {a} records on its own; {b} need a person in Excel.", { a: auto, b: excel }),
    evidence: groups.filter((g) => g.proposed > 0).slice(0, 3).map((g) => `${g.check_id}: ${g.proposed}`),
  }));

  return (
    <section className="mx-fbc" aria-label={t("Clean {object}", { object: o.label })}>
      <h2 className="mx-fbc-h">{t("Step {n}, {step} {object}", { n: n + 1, step: stepLabel(step), object: o.label })}</h2>
      <Stepper label={t("Clean steps")} size="compact" current={n} steps={STEPS.map((s) => ({ id: s, label: stepLabel(s) }))} />
      {step === "export" ? <ExportStep o={o} /> : step === "import" ? <ImportStep o={o} /> : <FixStep o={o} system={system} module={module} groups={groups} loading={q.isLoading} auto={auto} excel={excel} />}
      <nav className="mx-fbc-foot" aria-label={t("Clean steps")}>
        {n > 0 ? <Button variant="secondary" href={go(STEPS[n - 1])}>{t("Back: {step}", { step: stepLabel(STEPS[n - 1]) })}</Button> : <span />}
        {n < STEPS.length - 1 ? <Button variant="primary" href={go(STEPS[n + 1])}>{t("Next: {step}", { step: n + 1 === 2 ? t("Import workbooks") : stepLabel(STEPS[n + 1]) })}</Button> : null}
      </nav>
    </section>
  );
}

type Groups = ReturnType<typeof useWorkGroups>["data"] & object;

function FixStep({ o, system, module, groups, loading, auto, excel }: { o: ObjectRun; system: string; module: string; groups: Groups; loading: boolean; auto: number; excel: number }) {
  const fx = useFixture();
  const toast = useToast();
  const qc = useQueryClient();
  const [ask, setAsk] = useState(false);
  const [busy, setBusy] = useState(false);
  const fixable = groups.filter((g) => g.proposed > 0);

  const apply = async () => {
    setAsk(false);
    setBusy(true);
    let done = 0;
    try {
      for (const g of fixable) { await postAcceptAll(g.check_id, o.runId ?? undefined); done += 1; }
      toast(t("Auto-clean applied to {n} rules.", { n: done }), "good");
    } catch {
      toast(t("Auto-clean stopped after {n} rules.", { n: done }), "bad");
    } finally {
      setBusy(false);
      void qc.invalidateQueries({ queryKey: ["v2"] });
    }
  };

  if (loading) return <Skeleton lines={4} label={t("Loading the fixes")} />;
  const total = auto + excel;
  return (
    <div className="mx-fbc-two">
      <Card title={t("Fixed by Meridian")} sub={t("{a} records by auto-clean, {b} in Excel", { a: auto, b: excel })}>
        {total ? (
          <span className="mx-fb-stack" role="img" aria-label={t("{a} by auto-clean, {b} in Excel", { a: auto, b: excel })}>
            {auto ? <i data-tone="go" style={{ flexGrow: auto }} /> : null}
            {excel ? <i data-tone="watch" style={{ flexGrow: excel }} /> : null}
          </span>
        ) : null}
        {fixable.length ? (
          <ul className="mx-fbc-list" aria-label={t("Fixes Meridian can apply")}>
            {fixable.map((g) => (
              <li key={g.check_id}><span><code className="mx-code">{g.check_id}</code> {g.message ?? ""}</span><span className="mx-fbc-n">{g.proposed}</span></li>
            ))}
          </ul>
        ) : <EmptyState heading={t("Nothing to auto-clean")} body={t("No rule in this run has a fix Meridian can apply on its own.")} />}
        <div className="mx-fbc-actions">
          <Button variant="primary" disabled={!fixable.length || busy || !o.runId} onClick={() => setAsk(true)}>{t("Apply auto-clean")}</Button>
          <Button variant="secondary" href={withFixture(o.hrefWith(objectPath(system, module, "fixes"), { filter: "proposed" }), fx)}>{t("Review changes first")}</Button>
        </div>
        <Confirm open={ask} title={t("Apply auto-clean to {n} records?", { n: auto })} confirmLabel={t("Apply auto-clean")} cancelLabel={t("Cancel")} onConfirm={() => void apply()} onCancel={() => setAsk(false)}>
          <p>{t("Meridian accepts every proposed value for these rules. Each change is logged and can be reviewed under Fixes.")}</p>
        </Confirm>
      </Card>
      <Card title={t("With the business in Excel")} sub={t("{n} records need a person", { n: excel })}>
        <EmptyState heading={t("No workbook tracking per country owner yet")} body={t("Meridian does not yet record which owner holds which workbook. Export the workbook, send it, then import it when it comes back.")} />
        <p className="mx-fbc-note" data-testid="clean-aletheia">
          <strong>{t("Aletheia")}</strong>{" "}
          {excel === 0 ? t("Every open record has a fix Meridian can apply; no workbook needs to go out.")
            : auto === 0 ? t("No open record has an automatic fix; all {n} need the business in Excel.", { n: excel })
            : t("Apply auto-clean first: it removes {a} records, so the workbook carries only the {b} that need a person.", { a: auto, b: excel })}
        </p>
      </Card>
    </div>
  );
}

function ExportStep({ o }: { o: ObjectRun }) {
  return (
    <Card title={t("Export to Excel")} sub={t("The cleaning workbook for this object in this run, every failing record with its fix columns.")}>
      {o.runId
        ? <ExportMenu label={t("Download workbook")} summary={t("The cleaning workbook for this object in this run, every failing record with its fix columns.")} formats={[{ id: "xlsx", label: t("Excel workbook") }]} onExport={() => downloadCleaningWorkbook(o.runId ?? "", o.module)} />
        : <EmptyState heading={t("No run yet")} body={t("Pull the object first.")} />}
    </Card>
  );
}

function ImportStep({ o }: { o: ObjectRun }) {
  const qc = useQueryClient();
  const fx = useFixture();
  const router = useRouter();
  const run = o.runId ?? undefined;
  return (
    <Card title={t("Import workbooks")} sub={t("Drop the Excel file you cleaned.")}>
      <ImportSheet accept=".xlsx,.csv" fileLabel={t("Cleaned file")} hint={t("Drop the Excel file you cleaned.")} target={t("PROD")}
        validate={async (f) => {
          try { return validationOf(await checkCleaned(f, run, o.module)); }
          catch (e) {
            const c = checksOf(e);
            if (c) return validationOf(c);
            throw new Error(needsParent(e) && !run ? t("The file does not say which run it came from. Open this sheet from a run.") : uploadSentence(e, t("The file could not be checked.")));
          }
        }}
        apply={async (f, v) => {
          const r = await uploadCleaned(f, run, o.module, (v?.warnings ?? 0) > 0);
          void qc.invalidateQueries({ queryKey: ["next"] });
          router.push(withFixture(runPath(r.version_id), fx));
          return t("Uploaded. {n} values changed.", { n: r.applied });
        }} />
    </Card>
  );
}
