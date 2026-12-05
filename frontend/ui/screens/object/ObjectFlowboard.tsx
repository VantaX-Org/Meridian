"use client";

import { useMemo } from "react";
import { isAnalysed } from "@/lib/v2/run-label";
import { formatDate } from "@/lib/format";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { usePortfolio } from "@/lib/api/next/portfolio";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { useLandscape } from "@/lib/v2/queries";
import { DASH, int } from "@/lib/v2/score";
import {
  Badge, Button, Card, ChartFrame, CountryGates, DataTable, EmptyState, ErrorState, ExportMenu, FieldChip, HeroSkeleton, PageHeader, RunLines, ScoreRuler, SeverityPill, SeverityStrip, Skeleton, Stepper,
  useAletheia, useAletheiaScope, type Column, type Severity,
} from "@/ui/kit";
import { BOARD_COLS, boardCol, boardStatus, type BoardCol } from "@/ui/screens/home/board";
import { objectPath } from "@/ui/screens/home/links";
import { ObjectTabNav } from "@/ui/screens/object-tabs/TabFrame";
import { countryNote, countryRows } from "@/lib/v2/country";
import { ObjectModeSwitch } from "./ObjectModeSwitch";
import { answerFor } from "./answers";
import { compactCount, dqsOf, score as fmt } from "./format";
import { promptsFor } from "./ObjectScreen";
import { sevLabel } from "./RuleGrid";
import { SEV_ORDER, useObjectData } from "./useObjectData";
import { useObjectRun } from "./useObjectRun";

const colName = (c: BoardCol): string => ({ pull: t("Pull"), export: t("Export to Excel"), fix: t("Fix"), import: t("Import"), rescore: t("Re-score"), load: t("Load") })[c];

interface FieldRow { key: string; field: string | null; description: string; rules: number; failing: number; severity: Severity }

/** Object detail, the Flowboard way: where the object is in the clean cycle, how it scores, what holds it back, one next step. */
export function ObjectFlowboard({ system, module }: { system: string; module: string }) {
  useInterfaceLang();
  const fx = useFixture();
  const o = useObjectRun(system, module);
  const d = useObjectData(o);
  const pf = usePortfolio({}, true);
  const land = useLandscape(null);
  const chat = useAletheia();
  const href = (path: string) => withFixture(path, fx);
  const fixHref = (seg: "proposed" | "manual", rule?: string) => href(d.fixPath(seg, rule));
  const prompts = promptsFor(d);
  const points = [...o.heads].reverse().map((h, i) => ({ n: h.run_number ?? i + 1, axis: formatDate(h.run_at, "date"), shown: dqsOf(h, o.module), measured: h.dqs_summary?.[o.module]?.raw_score ?? null }));
  const withScore = points.filter((p) => p.shown !== null);
  const change = withScore.length > 1 ? (withScore[withScore.length - 1].shown as number) - (withScore[0].shown as number) : null;

  useAletheiaScope({
    key: `${system}/${module}`,
    label: t("Asking about {object}", { object: o.label }),
    suggestions: prompts.map((p) => p.text),
    context: { module: o.module, ...(o.runId ? { version_id: o.runId } : {}) },
    answer: (prompt) => {
      const id = prompts.find((p) => p.text === prompt)?.id;
      return id ? answerFor(id, d, fixHref, (rid) => window.location.assign(href(`/r/${encodeURIComponent(rid)}`))) : null;
    },
  });

  // One row per SAP field: the rules that fail on it, their records added up, the worst severity.
  const fields = useMemo<FieldRow[]>(() => {
    const m = new Map<string, FieldRow>();
    for (const r of d.failing) {
      const key = r.field ?? "";
      const row = m.get(key) ?? { key, field: r.field, description: r.field_description ?? "", rules: 0, failing: 0, severity: r.severity };
      row.rules += 1;
      row.failing += r.affected_count;
      if (SEV_ORDER.indexOf(r.severity) < SEV_ORDER.indexOf(row.severity)) row.severity = r.severity;
      m.set(key, row);
    }
    return [...m.values()].sort((a, b) => SEV_ORDER.indexOf(a.severity) - SEV_ORDER.indexOf(b.severity) || b.failing - a.failing);
  }, [d.failing]);

  if (d.loading) return <div aria-busy="true"><HeroSkeleton label={t("Loading the object")} /><Skeleton lines={6} label={t("Loading the rules")} /></div>;
  if (d.error) return <ErrorState heading={t("The object could not be loaded")} retryLabel={t("Try again")} onRetry={d.retry} />;

  const latest = (o.heads.find((h) => isAnalysed(h.status)) ?? o.heads[0])?.id ?? null;
  const onLatest = !latest || !o.runId || o.runId === latest;
  const row = pf.data?.objects.find((r) => objectPath(r, land.data?.systems ?? []) === `/o/${system}/${module.replace(/_/g, "-")}`);
  const col = row ? boardCol(row) : null;
  const status = boardStatus({ composite_score: d.now });
  const steps = BOARD_COLS.map((c) => ({ id: c, label: colName(c) }));
  const labels = { atRisk: t("At risk"), go: t("Go"), cap70: t("Cap at 70"), cap85: t("Cap at 85"), measured: (n: number) => t("Measured {n}", { n }) };
  const byCountry = countryRows(o.run?.dqs_summary?.[o.module]?.by_country);
  const marks = d.now === null ? [] : [{ id: "object", label: o.label, shown: d.now, measured: null }];

  const columns: Column<FieldRow>[] = [
    { key: "field", label: t("Field"), width: 320, value: (x) => x.field ?? "", sort: (x) => x.field ?? "", render: (x) => (x.field ? <FieldChip code={x.field} description={x.description} /> : DASH) },
    { key: "rules", label: t("Rules"), align: "end", sort: (x) => x.rules, render: (x) => int(x.rules) },
    { key: "failing", label: t("Failing records"), align: "end", sort: (x) => x.failing, render: (x) => int(x.failing) },
    { key: "severity", label: t("Severity"), sort: (x) => SEV_ORDER.indexOf(x.severity), render: (x) => <SeverityPill sev={x.severity} label={sevLabel(x.severity)} /> },
  ];

  return (
    <>
      <PageHeader
        title={o.label}
        crumbs={[{ label: t("Objects"), href: href("/o") }, { label: o.systemName }, { label: o.label }]}
        status={<Badge tone={status === "ready" ? "go" : status === "held" ? "watch" : "neutral"}>{status === "ready" ? t("Ready") : status === "held" ? t("Held under 85") : t("Not scored yet")}</Badge>}
        stepper={<Stepper label={t("Where this object is in the clean cycle")} current={col ? BOARD_COLS.indexOf(col) : -1} steps={steps} />}
        meta={[o.systemName, o.run?.run_at ? t("As of {date}", { date: formatDate(o.run.run_at, "datetime") }) : null, d.cell ? t("{n} records checked against {m} rules", { n: compactCount(d.cell.records_checked ?? 0), m: d.measured }) : null]}
        actions={onLatest
          ? <><ObjectModeSwitch module={o.module} label={o.label} /><Button variant="secondary" href={fixHref("proposed")}>{t("Fix records")}</Button><Button variant="primary" href={href(`/o/${system}/${module}/clean`)}>{t("Continue: Fix")}</Button></>
          : <Button variant="primary" href={o.hrefWith(`/o/${system}/${module}`, { run: latest })}>{t("Open the current run to act")}</Button>}
      />
      <ObjectTabNav o={o} system={system} module={module} active="overview" />

      <div className="mx-split">
        <div className="mx-col">
          <Card title={t("DQS by country")} sub={t("Gates at 70 and 85")}>
            <p className="mx-hero-n" data-testid="object-dqs">{d.now === null ? DASH : fmt(d.now)}</p>
            <ScoreRuler marks={marks} labels={labels} ariaLabel={t("Score of this object against the gates")} showName={false} />
            {byCountry.length
              ? <CountryGates rows={byCountry} label={t("DQS by country")} note={countryNote} noScore={DASH} />
              : <p className="mx-muted" data-testid="country-gap">{t("Per-country scores are not reported for this object yet. The ruler shows the whole object.")}</p>}
          </Card>
          <Card title={t("Failing rules by severity")} action={<Button variant="ghost" href={href(`/o/${system}/${module}/analysis`)}>{t("Full analysis")}</Button>}>
            <SeverityStrip
              tiles={d.bySev.filter((s) => s.sev !== "info").map((s) => ({ sev: s.sev, label: sevLabel(s.sev), rules: s.rules, records: t("{n} records", { n: compactCount(s.records) }) }))}
              rulesLabel={(n) => t("{n} rules", { n })}
              onSelect={(sev) => window.location.assign(href(`/o/${system}/${module}/analysis?rules.f.severity=${sev}`))}
            />
          </Card>
        </div>
        <div className="mx-col">
          <Card title={t("Score by run")} action={<Button variant="ghost" href={href(`/o/${system}/${module}/trend`)}>{t("Trend")}</Button>}>
            {points.length > 1 ? (
              <ChartFrame label={t("Score by run")} reading={change === null ? t("Score by run") : t("From {a} to {b} over {n} runs", { a: fmt(withScore[0].shown as number), b: fmt(withScore[withScore.length - 1].shown as number), n: withScore.length })} rows={points} rowKey={(p) => String(p.n)}
                columns={[{ key: "n", label: t("Run") }, { key: "axis", label: t("Date") }, { key: "shown", label: t("Shown"), align: "end", render: (p) => (p.shown === null ? "" : fmt(p.shown)) }, { key: "measured", label: t("Measured"), align: "end", render: (p) => (p.measured === null ? "" : fmt(p.measured)) }]}>
                <RunLines points={points} ariaLabel={t("Score by run")} labels={{ shown: t("Shown"), measured: t("Measured"), go: t("Go"), gate: t("Gate 70") }} onSelect={(p) => { const h = [...o.heads].reverse().find((x, i) => (x.run_number ?? i + 1) === p.n); if (h && h.id !== o.runId) window.location.assign(href(o.hrefWith(`/o/${system}/${module}`, { run: h.id }))); }} />
              </ChartFrame>
            ) : <p>{t("Not enough runs to draw a trend yet.")}</p>}
          </Card>
          <Card title={t("Ask Aletheia")} sub={t("Scoped to {object}", { object: o.label })}>
            <div className="mx-links" role="group" aria-label={t("Suggested questions")}>
              {prompts.map((p) => <Button key={p.id} variant="secondary" onClick={() => chat.ask(p.text)}>{p.text}</Button>)}
            </div>
          </Card>
        </div>
      </div>

      <Card
        title={t("Fields holding this object back")}
        sub={t("Failing records are added up across the rules of a field.")}
        action={<ExportMenu label={t("Export to Excel")} disabled={!d.download} summary={d.download ? t("The cleaning workbook for this object in this run, every failing record with its fix columns.") : t("No run yet")}
          formats={[{ id: "xlsx", label: t("Excel workbook") }]} onExport={() => (d.download ? d.download() : Promise.reject(new Error(t("No run yet"))))} />}
      >
        {fields.length
          ? <DataTable columns={columns} rows={fields} rowKey={(x) => x.key} label={t("Fields holding this object back")} height={320} />
          : <EmptyState heading={t("No failing field in this run")} body={t("Every measured rule passes.")} />}
      </Card>
    </>
  );
}
