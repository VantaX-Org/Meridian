"use client";

import { useState } from "react";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { moduleText } from "@/lib/v2/labels";
import { describeField } from "@/lib/v2/sap-fields";
import { useCompareSets, useCompareSummary, useRun, type Change, type CompareRecord } from "@/lib/api/next/runs";
import { Button, Card, Chip, DataTable, EmptyState, ErrorState, FieldChip, PageHeader, ScreenTabs, Skeleton, StatTile, useAletheiaScope, type Column } from "@/ui/kit";
import { answer } from "./answers";
import { CompareBoard } from "./CompareBoard";
import { CompareObject, capRuns } from "./CompareObject";
import { CompareSteps } from "./CompareSteps";
import { PairedDepth } from "./PairedDepth";
import { CompareRecordsCard } from "./CompareRecordsCard";
import { JobHairline } from "./JobHairline";
import { modulesOf, runPath, runTitle } from "./util";
import "./runs.css";
import { useCrumbs, Cycle as CleanCycle } from "@/ui/screens/flow";

const CHANGES: Change[] = ["new", "resolved", "regressed", "persisting"];
const changeText = (c: Change) => ({ new: t("Newly failing"), resolved: t("Fixed"), regressed: t("Got worse"), persisting: t("Still failing") })[c];
const cell = (v: Record<string, unknown> | null) => (v ? Object.entries(v).map(([k, x]) => { const d = describeField(k); return `${k}${d ? ` (${d})` : ""} = ${String(x) || t("blank")}`; }).join(", ") : "");

export function RunCompare({ a, b, runs, objects }: { a: string; b: string; runs?: readonly string[]; objects?: readonly string[] }) {
  useInterfaceLang();
  const fx = useFixture();
  const crumbs = useCrumbs();
  const href = (p: string) => withFixture(p, fx);
  const [change, setChange] = useState<Change | "">("");
  const [check, setCheck] = useState("");
  const ra = useRun(a);
  const rb = useRun(b);
  const sum = useCompareSummary(a, b);
  const sets = useCompareSets({ v1: a, v2: b, change: change || undefined, check_id: check || undefined, limit: 200 });
  const s = sum.data;
  useAletheiaScope({
    key: `compare:${a}:${b}`,
    label: t("Asking about this comparison"),
    suggestions: [t("What changed most?")],
    answer: () => {
      if (!s) return answer(t("The comparison has not loaded yet."), []);
      const top = [...s.checks].sort((x, y) => y.new + y.regressed - (x.new + x.regressed))[0];
      return answer(t("{fixed} records are fixed and {added} are newly failing.", { fixed: s.totals.resolved, added: s.totals.new }), top ? [`${top.check_id}: ${top.new + top.regressed}`] : []);
    },
  });
  if (sum.isLoading) return <div className="mx-col"><JobHairline /><Skeleton lines={8} label={t("Loading the comparison")} /></div>;
  if (sum.isError || !s) return <ErrorState heading={t("The comparison could not be loaded")} retryLabel={t("Try again")} onRetry={() => sum.refetch()} />;
  const cols: Column<CompareRecord>[] = [
    { key: "change", label: t("Change"), render: (r) => changeText(r.change) },
    { key: "rule", label: t("Rule"), render: (r) => <FieldChip code={r.check_id} description={moduleText(r.module)} /> },
    { key: "key", label: t("Record"), render: (r) => <code className="mx-code">{r.record_key}</code> },
    { key: "before", label: t("Before"), render: (r) => cell(r.values_before) },
    { key: "after", label: t("After"), render: (r) => cell(r.values_after) },
    { key: "why", label: t("Why"), render: (r) => r.reason ?? "" },
  ];
  const rows = sets.data?.records ?? [];
  return (
    <div className="mx-col">
      <JobHairline />
      <PageHeader crumbs={crumbs("runs", t("Compare runs"))} stepper={<CleanCycle at="compare" />} title={t("{fixed} records are fixed and {added} are newly failing between the two runs.", { fixed: s.totals.resolved ?? 0, added: s.totals.new ?? 0 })}
        lead={t("Every record is compared by key, first run to second. {worse} got worse and {still} still fail.", { worse: s.totals.regressed ?? 0, still: s.totals.persisting ?? 0 })}
        tabs={<ScreenTabs label={t("Objects views")} active="paired" tabs={[
          { id: "all", label: t("All objects"), href: href("/o"), title: t("Every object at its latest run") },
          { id: "detail", label: t("Object detail"), href: null, title: t("Open an object from All objects") },
          { id: "paired", label: t("Paired run"), href: href(`/run/${a}/vs/${b}`), title: t("This comparison of two runs") },
        ]} />}
        context={`${ra.data ? runTitle(ra.data) : a} ${t("with")} ${rb.data ? runTitle(rb.data) : b}`}
        actions={<span className="rn-row-actions"><Button variant="secondary" href={href(runPath(a))}>{t("Open first run")}</Button><Button variant="secondary" href={href(runPath(b))}>{t("Open second run")}</Button></span>} />
      <CompareBoard a={a} b={b} module={objects?.[0] ?? (ra.data ? modulesOf(ra.data)[0] ?? null : null)} />
      <PairedDepth module={objects?.[0] ?? (ra.data ? modulesOf(ra.data)[0] ?? null : null)} runId={a} />
      <CompareRecordsCard v2={b} v1={a} />
      <dl className="mx-tiles">{CHANGES.map((c) => <StatTile key={c} label={changeText(c)} value={s.totals[c] ?? 0} note={t("Records, first run to second")} />)}</dl>
      <Card title={t("Rules that changed")} sub={t("Pick a rule to see its records.")}>
        <div className="rn-filters">
          <Chip selected={!change} onClick={() => setChange("")}>{t("All changes")}</Chip>
          {CHANGES.map((c) => <Chip key={c} selected={change === c} onClick={() => setChange(c)} count={s.totals[c] ?? 0}>{changeText(c)}</Chip>)}
        </div>
        <div className="rn-filters">
          <Chip selected={!check} onClick={() => setCheck("")}>{t("All rules")}</Chip>
          {s.checks.slice(0, 12).map((c) => <Chip key={c.check_id} selected={check === c.check_id} onClick={() => setCheck(c.check_id)}>{c.check_id}</Chip>)}
        </div>
      </Card>
      <Card title={t("Records")} sub={t("{n, plural, one {# record} other {# records}}", { n: sets.data?.total ?? 0 })}>
        {sets.isLoading ? <Skeleton lines={5} label={t("Loading the records")} /> : rows.length === 0 ? <EmptyState heading={t("No records here")} body={t("Nothing changed for this choice.")} /> : (
          <DataTable columns={cols} rows={rows} rowKey={(r) => `${r.check_id}/${r.record_key}/${r.change}`} label={t("Changed records")} height={420} />
        )}
      </Card>
      {runs && capRuns(runs).length > 2 ? <CompareSteps ids={capRuns(runs)} /> : null}
      <CompareObject ids={runs?.length ? runs : [a, b]} objects={objects} />
    </div>
  );
}
