"use client";

import { useMemo, useState } from "react";
import { isAnalysed } from "@/lib/v2/run-label";
import { formatDate } from "@/lib/format";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { usePortfolio } from "@/lib/api/next/portfolio";
import { usePaired, useRuleHeatmap, type HeatBy } from "@/lib/api/next/depth";
import { useSimulation } from "@/lib/v2/step9-queries";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { useLandscape } from "@/lib/v2/queries";
import { DASH, int } from "@/lib/v2/score";
import { moduleText } from "@/lib/v2/labels";
import {
  AletheiaInline, Badge, Button, Card, ChartFrame, CountryGates, DataTable, DqsTriple, StageScore, EmptyState, ErrorState, ExportMenu, FailHeat, FieldChip, HeroSkeleton, PageHeader, RunLines, ScoreRuler, SeverityPill, SeverityStrip, Skeleton, Stepper, TabPanel, Tabs,
  useAletheia, useAletheiaScope, type Column, type Severity,
} from "@/ui/kit";
import { BOARD_COLS, boardCol, boardStatus, type BoardCol } from "@/ui/screens/home/board";
import { objectPath } from "@/ui/screens/home/links";
import { ObjectTabNav } from "@/ui/screens/object-tabs/TabFrame";
import { countryName, countryNote, countryRows } from "@/lib/v2/country";
import "./objectd.css";
import { ObjectModeSwitch } from "./ObjectModeSwitch";
import { answerFor } from "./answers";
import { compactCount, dqsOf, score as fmt } from "./format";
import { promptsFor } from "./ObjectScreen";
import { sevLabel } from "./RuleGrid";
import { SEV_ORDER, useObjectData } from "./useObjectData";
import { useObjectRun } from "./useObjectRun";

const colName = (c: BoardCol): string => ({ pull: t("Pull"), export: t("Export to Excel"), fix: t("Fix"), import: t("Import"), rescore: t("Re-score"), load: t("Load") })[c];

interface FieldRow { worstIn: string | null; key: string; field: string | null; description: string; rules: number; failing: number; severity: Severity; ruleId: string; ruleName: string; ruleFailing: number }

/** Object detail, the Flowboard way: where the object is in the clean cycle, how it scores, what holds it back, one next step. */
export function ObjectFlowboard({ system, module }: { system: string; module: string }) {
  useInterfaceLang();
  const fx = useFixture();
  const o = useObjectRun(system, module);
  const d = useObjectData(o);
  const pf = usePortfolio({}, true);
  const land = useLandscape(null);
  const chat = useAletheia();
  const [by, setBy] = useState<HeatBy>("plant");
  const heat = useRuleHeatmap(o.module, o.runId, by);
  const paired = usePaired(o.module, o.runId);
  const autoRules = useMemo(() => d.groups.filter((g) => Math.min(g.proposed, g.open) > 0).map((g) => g.check_id), [d.groups]);
  const sim = useSimulation(autoRules.length && o.runId ? { module: o.module, run_id: o.runId, ...(o.systemId ? { system_id: o.systemId } : {}), rules: autoRules } : null);
  const projected = sim.data?.after.score ?? null;
  const href = (path: string) => withFixture(path, fx);
  const fixHref = (seg: "proposed" | "manual", rule?: string) => href(d.fixPath(seg, rule));
  const prompts = promptsFor(d);
  const points = [...o.heads].reverse().map((h, i) => ({ n: h.run_number ?? i + 1, axis: formatDate(h.run_at, "date"), shown: dqsOf(h, o.module), measured: h.dqs_summary?.[o.module]?.raw_score ?? null }));
  const shownPoints = projected === null || !points.length ? points : [...points, { n: points[points.length - 1].n + 1, axis: t("Projected"), shown: projected, measured: null }];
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
    const colLabel = new Map((heat.data?.columns ?? []).map((c) => [c.key, c.label]));
    const worstOf = new Map((heat.data?.rows ?? []).map((h) => [h.check_id, h.worst ? `${colLabel.get(h.worst.key) ?? h.worst.key} (${int(h.worst.records)})` : null]));
    for (const r of d.failing) {
      const key = r.field ?? "";
      const row = m.get(key) ?? { worstIn: null, key, field: r.field, description: r.field_description ?? "", rules: 0, failing: 0, severity: r.severity, ruleId: r.check_id, ruleName: r.name, ruleFailing: 0 };
      row.rules += 1;
      row.failing += r.affected_count;
      if (r.affected_count > row.ruleFailing) { row.ruleFailing = r.affected_count; row.ruleId = r.check_id; row.ruleName = r.name; row.worstIn = worstOf.get(r.check_id) ?? null; }
      if (SEV_ORDER.indexOf(r.severity) < SEV_ORDER.indexOf(row.severity)) row.severity = r.severity;
      m.set(key, row);
    }
    return [...m.values()].sort((a, b) => SEV_ORDER.indexOf(a.severity) - SEV_ORDER.indexOf(b.severity) || b.failing - a.failing);
  }, [d.failing, heat.data]);

  if (d.loading) return <div aria-busy="true"><HeroSkeleton label={t("Loading the object")} /><Skeleton lines={6} label={t("Loading the rules")} /></div>;
  if (d.error) return <ErrorState heading={t("The object could not be loaded")} retryLabel={t("Try again")} onRetry={d.retry} />;

  const latest = (o.heads.find((h) => isAnalysed(h.status)) ?? o.heads[0])?.id ?? null;
  const onLatest = !latest || !o.runId || o.runId === latest;
  const row = pf.data?.objects.find((r) => objectPath(r, land.data?.systems ?? []) === `/o/${system}/${module.replace(/_/g, "-")}`);
  const col = row ? boardCol(row) : null;
  const cycleFacts = (c: NonNullable<typeof row>["cycle"] | undefined): string | null => (c ? [t("Cycle {n}", { n: c.number }), c.since ? t("since {date}", { date: formatDate(c.since, "date") }) : null, c.downloaded_at ? t("workbook downloaded {date}{by}", { date: formatDate(c.downloaded_at, "date"), by: c.downloaded_by ? ` ${t("by {name}", { name: c.downloaded_by })}` : "" }) : null].filter(Boolean).join(", ") : null);
  const status = boardStatus({ composite_score: d.now });
  const steps = BOARD_COLS.map((c) => ({ id: c, label: colName(c) }));
  const labels = { atRisk: t("At risk"), go: t("Go"), cap70: t("Cap at 70"), cap85: t("Cap at 85"), measured: (n: number) => t("Measured {n}", { n }) };
  const byCountry = countryRows(o.run?.dqs_summary?.[o.module]?.by_country);
  const weak = byCountry.filter((c) => c.score !== null).sort((a, b) => (a.score as number) - (b.score as number))[0] ?? null;
  const worst = d.failing.reduce<(typeof d.failing)[number] | null>((w, r) => (!w || r.affected_count > w.affected_count ? r : w), null);
  const gap = d.now === null ? null : 85 - d.now;
  const headline = d.now === null ? o.label : gap !== null && gap > 0 ? t("{object} is at {score}, {gap} points short of the load gate.", { object: o.label, score: fmt(d.now), gap: fmt(gap) }) : t("{object} is at {score}, past the load gate.", { object: o.label, score: fmt(d.now) });
  const lead = [
    weak && weak.score !== null ? t("{country} is the lowest at {score}.", { country: weak.name, score: fmt(weak.score) }) : "",
    worst ? t("The largest failing rule is {id} {name}, with {n} records.", { id: worst.check_id, name: worst.name, n: compactCount(worst.affected_count) }) : t("Every measured rule passes."),
  ].filter(Boolean).join(" ");
  const marks = d.now === null ? [] : [{ id: "object", label: o.label, shown: d.now, measured: null }];

  const columns: Column<FieldRow>[] = [
    { key: "field", label: t("Field"), width: 320, value: (x) => x.field ?? "", sort: (x) => x.field ?? "", render: (x) => (x.field ? <FieldChip code={x.field} description={x.description} /> : DASH) },
    { key: "rule", label: t("Rule"), width: 260, value: (x) => x.ruleId, sort: (x) => x.ruleId, render: (x) => <span><a className="mx-link" href={href(`/r/${encodeURIComponent(x.ruleId)}`)}><code className="mx-code">{x.ruleId}</code></a> {x.ruleName}</span> },
    { key: "rules", label: t("Rules"), align: "end", sort: (x) => x.rules, render: (x) => int(x.rules) },
    { key: "failing", label: t("Failing records"), align: "end", sort: (x) => x.failing, render: (x) => int(x.failing) },
    { key: "worst", label: t("Worst in"), value: (x) => x.worstIn ?? "", render: (x) => x.worstIn ?? DASH },
    { key: "severity", label: t("Severity"), sort: (x) => SEV_ORDER.indexOf(x.severity), render: (x) => <SeverityPill sev={x.severity} label={sevLabel(x.severity)} /> },
  ];

  return (
    <>
      <PageHeader
        variant="stage"
        title={headline}
        visual={<StageScore value={d.now} label={t("Object score")} naLabel={DASH} caption={t("Shown score of this run")} fieldLabel={t("Countries, coloured by their gate")}
          field={byCountry.map((c) => ({ id: c.code, label: `${c.code} ${c.name}${c.score === null ? "" : ` ${fmt(c.score)}`}`, tone: c.score === null ? "none" : c.score >= 85 ? "go" : c.score >= 70 ? "watch" : "stop" }))} />}
        lead={lead}
        context={o.label}
        crumbs={[{ label: t("Objects"), href: href("/o") }, { label: o.systemName }, { label: o.label }]}
        status={<Badge tone={status === "ready" ? "go" : status === "held" ? "watch" : "neutral"}>{status === "ready" ? t("Ready") : status === "held" ? t("Held under 85") : t("Not scored yet")}</Badge>}
        stepper={<Stepper label={t("Where this object is in the clean cycle")} current={col ? BOARD_COLS.indexOf(col) : -1} steps={steps} />}
        meta={[o.systemName, o.run?.run_at ? t("As of {date}", { date: formatDate(o.run.run_at, "datetime") }) : null, cycleFacts(row?.cycle), d.cell ? t("{n} records checked against {m} rules", { n: compactCount(d.cell.records_checked ?? 0), m: d.measured }) : null]}
        actions={onLatest
          ? <><ObjectModeSwitch module={o.module} label={o.label} /><Button variant="secondary" href={fixHref("proposed")}>{t("Fix records")}</Button><Button variant="primary" size="xl" href={href(`/o/${system}/${module}/clean`)} title={t("Open the clean cycle for this object")}>{t("Continue cleaning")}</Button></>
          : <Button variant="primary" href={o.hrefWith(`/o/${system}/${module}`, { run: latest })}>{t("Open the current run to act")}</Button>}
      />
      <ObjectTabNav o={o} system={system} module={module} active="overview" />

      <div className="mx-od">
        <div className="mx-od-main">
      <div className="mx-split">
        <div className="mx-col">
          <Card title={t("Score by country against the gates")} sub={t("Gates at 70 and 85")}>
            <p className="mx-hero-n" data-testid="object-dqs">{d.now === null ? DASH : fmt(d.now)}</p>
            <ScoreRuler marks={marks} labels={labels} ariaLabel={t("Score of this object against the gates")} showName={false} />
            {byCountry.length
              ? <CountryGates rows={byCountry} label={t("Score by country against the gates")} note={countryNote} noScore={DASH} />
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
              <ChartFrame label={t("Score by run")} reading={change === null ? t("Score by run") : t("From {a} to {b} over {n} runs", { a: fmt(withScore[0].shown as number), b: fmt(withScore[withScore.length - 1].shown as number), n: withScore.length })} rows={shownPoints} rowKey={(p) => String(p.n)}
                columns={[{ key: "n", label: t("Run") }, { key: "axis", label: t("Date") }, { key: "shown", label: t("Shown"), align: "end", render: (p) => (p.shown === null ? "" : fmt(p.shown)) }, { key: "measured", label: t("Measured"), align: "end", render: (p) => (p.measured === null ? "" : fmt(p.measured)) }]}>
                <RunLines points={shownPoints} ariaLabel={t("Score by run")} labels={{ shown: t("Shown"), measured: t("Measured"), go: t("Go"), gate: t("Gate 70") }} onSelect={(p) => { const h = [...o.heads].reverse().find((x, i) => (x.run_number ?? i + 1) === p.n); if (h && h.id !== o.runId) window.location.assign(href(o.hrefWith(`/o/${system}/${module}`, { run: h.id }))); }} />
              </ChartFrame>
            ) : <p>{t("Not enough runs to draw a trend yet.")}</p>}
            <p className="mx-muted" data-testid="projection">{projected !== null ? t("The last point is the projected score once the auto-clean of {n} rules applies.", { n: autoRules.length }) : sim.isLoading ? t("Working out the projected score.") : t("No projection: no rule has a proposed fix, or the simulation returned none for this run.")}</p>
          </Card>
        </div>
      </div>

      <Card title={t("Source, projected and actual")} sub={t("The score of the source run, what the target should score, and what it scored after the load.")}>
        {paired.isLoading ? <Skeleton lines={3} label={t("Loading the scores")} />
          : paired.data && paired.data.source !== null
            ? <DqsTriple scores={[{ module: o.module, source: paired.data.source, projected: paired.data.projected, actual: paired.data.actual, ...(paired.data.actual_reason ? { actual_reason: paired.data.actual_reason } : {}) }]}
              labels={{ source: t("Source score"), projected: t("Projected target score"), actual: t("Actual target score"), na: t("Not available"), reasonSourceToProjected: paired.data.projected_reason ?? t("Mapping and cleaning change the score from source to target."), reasonProjectedToActual: t("The load changes it from projected to actual.") }} nameOf={moduleText} />
            : <EmptyState heading={t("No scores for this pair")} body={paired.data?.reason ?? t("The paired scores could not be loaded for this comparison.")} />}
      </Card>

      <Card title={t("Where rules fail")} sub={t("Failing records of the largest rules, by plant or by country. Darker means more.")}>
        <Tabs idBase="heat" label={t("Split the failing records by")} value={by} onChange={(v) => setBy(v as HeatBy)} items={[{ id: "plant", label: t("By plant") }, { id: "country", label: t("By country") }]} />
        <TabPanel idBase="heat" value={by}>
          {heat.isLoading ? <Skeleton lines={4} label={t("Loading where rules fail")} />
            : heat.data && heat.data.rows.length && heat.data.columns.length
              ? <FailHeat ariaLabel={t("Failing records by rule and {by}", { by: by === "plant" ? t("plant") : t("country") })} none={DASH} columns={heat.data.columns.map((c) => ({ key: c.key, label: c.label }))}
                rows={heat.data.rows.map((h) => ({ id: h.check_id, head: <span><code className="mx-code">{h.check_id}</code>{h.field ? <> <FieldChip code={h.field} description={d.failing.find((f) => f.check_id === h.check_id)?.field_description ?? ""} /></> : null}</span>, cells: h.cells }))} />
              : <EmptyState heading={t("Nothing to split")} body={heat.data?.reason ?? t("The split could not be loaded for this run.")} />}
        </TabPanel>
        {heat.data?.sampled ? <p className="mx-muted">{t("The country split is read from a sample of the failing records.")}</p> : null}
        {heat.data?.truncated ? <p className="mx-muted">{t("Only the largest rules and columns are shown.")}</p> : null}
      </Card>

      <Card
        title={t("Fields holding this object back")}
        sub={t("Failing records are added up across the rules of a field.")}
        action={<ExportMenu label={t("Export to Excel")} disabled={!d.download} tip={!d.download ? t("No run yet") : undefined} summary={d.download ? t("The cleaning workbook for this object in this run, every failing record with its fix columns.") : t("No run yet")}
          formats={[{ id: "xlsx", label: t("Excel workbook") }]} onExport={() => (d.download ? d.download() : Promise.reject(new Error(t("No run yet"))))} />}
      >
        {fields.length
          ? <DataTable columns={columns} rows={fields} rowKey={(x) => x.key} label={t("Fields holding this object back")} height={320} />
          : <EmptyState heading={t("No failing field in this run")} body={t("Every measured rule passes.")} />}
      </Card>
        </div>
        <AletheiaInline
          title={t("Aletheia")} scope={t("Scope: {object}", { object: o.label })}
          question={prompts[0]?.text ?? null} empty={t("There is nothing to explain yet. Run a score first.")}
          answer={worst ? [t("{id} {name} fails on {n} of {m} checked records.", { id: worst.check_id, name: worst.name, n: compactCount(worst.affected_count), m: compactCount(d.cell?.records_checked ?? worst.affected_count) })] : []}
          evidenceLabel={t("Evidence")}
          evidence={[...(worst ? [{ id: "rule", label: t("Rule {id}", { id: worst.check_id }), href: href(`/r/${encodeURIComponent(worst.check_id)}`) }] : []), ...(weak ? [{ id: "country", label: `${weak.code} ${countryName(weak.code)}` }] : [])]}
          actions={[
            ...(worst ? [{ id: "fail", label: t("Show the {n} failing records", { n: compactCount(worst.affected_count) }), href: fixHref("proposed", worst.check_id), title: t("Open the failing records of the largest rule") }] : []),
            { id: "chat", label: t("Ask Aletheia more"), onClick: () => chat.setOpen(true), title: t("Open the chat scoped to this object") },
          ]}
          askLabel={t("Ask about this object")} askPlaceholder={t("Ask about this object")} askButton={t("Ask")}
          onAsk={(q) => void chat.ask(q)} />
      </div>
    </>
  );
}
