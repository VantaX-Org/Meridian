"use client";

import Link from "next/link";
import { useState } from "react";
import {
  getCauseClusters, getCleansing, getExec, getFindings, getImpact, getOverview, getOwners, getProvenCost, getTrends,
  submitInsightFeedback, type AletheiaFinding, type InsightOverview, type ProvenCost,
} from "@/lib/api/v2/insights";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { describeField } from "@/lib/v2/sap-fields";
import { labelText } from "@/lib/v2/labels";
import { statusBadge } from "@/lib/v2/status-vocab";
import { useRuleText } from "@/lib/v2/sys-queries";
import { Badge, BarList, Button, Card, EmptyState, FieldChip, PageHeader, SeverityPill, Sheet, StatTile, Tabs, deltaOf, TrendArea, Waterfall, useAletheiaScope, useToast } from "@/ui/kit";
import { useCrumbs } from "@/ui/screens/flow";
import { signed } from "../object/format";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { InsightsBoard } from "./InsightsBoard";
import { Exposure } from "./Exposure";
import { useWorkSummary } from "@/lib/v2/work-queries";
import { MoneyCard } from "./MoneyCard";
import { Briefing, ConfigImpact } from "./InsightsD";
import { WhereFrom } from "../work/WhereFrom";
import { Gate, InsightsNav, Mod, Tbl, day, money, n0, n1, pc, sevLabel, sevOf, useQ } from "./shared";

type TabId = "overview" | "rules" | "causes" | "trends" | "cleansing" | "impact" | "cost" | "owners" | "duplicates" | "exec";

/** Two screens of five views each: what was found, and what it costs and who owns it. */
export type InsightSet = "findings" | "money";
const tabItems = (set: InsightSet): { id: TabId; label: string }[] => set === "findings"
  ? [{ id: "overview", label: t("Overview") }, { id: "rules", label: t("Rules") }, { id: "causes", label: t("Root causes") },
     { id: "duplicates", label: t("Duplicates") }, { id: "trends", label: t("Trends") }]
  : [{ id: "impact", label: t("Impact") }, { id: "cost", label: t("Proven cost") }, { id: "cleansing", label: t("Cleansing") },
     { id: "owners", label: t("Owners") }, { id: "exec", label: t("Executive") }];

const fieldChip = (f: string | null) => (f ? <FieldChip code={f} description={describeField(f) ?? ""} /> : t("n/a"));

function Overview() {
  const q = useQ("overview", getOverview);
  const o = q.data;
  return (
    <Gate q={q} empty={!o || o.version_id === null} emptyHeading={t("No run to read yet")} emptyBody={t("Insights appear after the first measured run.")}>
      {o ? (
        <div className="b8-stack">
          {o.narrative ? <p className="b8-narr">{o.narrative}</p> : null}
          <dl className="mx-tiles">
            <ScoreTile dqs={o.dqs} />
            <StatTile label={t("Blocking rules")} value={n0(o.blockers?.count)} delta={blockerDelta(o.blockers)} note={o.blockers?.previous == null ? t("Critical rules that stop a load, first run") : t("{n} on the last run", { n: n0(o.blockers.previous) })} />
            <StatTile label={t("Fixable by Aletheia")} value={pc(o.auto_fixable?.pct)} note={t("{n} of {m} failing records", { n: n0(o.auto_fixable?.records), m: n0(o.auto_fixable?.failing_records) })} bar={o.auto_fixable?.pct ?? 0} barTone="data" />
            <StatTile label={t("Value at risk")} value={money(o.value_at_risk?.worst_l1_amount, o.value_at_risk?.currency)} note={o.value_at_risk?.worst_l1 ? t("Worst area {l1}, {n} features blocked", { l1: o.value_at_risk.worst_l1, n: n0(o.value_at_risk.features_blocked) }) : t("No area carries value at risk")} />
          </dl>
          {o.dqs?.capped && o.dqs.cap_reason ? <p className="mx-muted">{o.dqs.cap_reason}</p> : null}
          <p className="mx-muted">{o.run_label ?? o.version_id}, {day(o.run_at)}</p>
          <Rules />
        </div>
      ) : null}
    </Gate>
  );
}

function Rules({ filter }: { filter?: (f: AletheiaFinding) => boolean }) {
  const q = useQ("findings", () => getFindings());
  const rows = (q.data?.findings ?? []).filter(filter ?? (() => true));
  const cur = q.data?.currency;
  return (
    <Gate q={q} empty={rows.length === 0} emptyHeading={filter ? t("No duplicate work found") : t("No failing rules")} emptyBody={filter ? t("Aletheia found no object with duplicates to merge.") : t("Every measured rule passes on the current run.")}>
      <Tbl id={filter ? "duplicate-findings" : "aletheia-findings"} label={filter ? t("Duplicate findings") : t("Aletheia findings")} rows={rows} rowKey={(r) => r.id} cols={[
        { key: "sev", label: t("Severity"), render: (r) => <SeverityPill sev={sevOf(r.severity)} label={sevLabel(r.severity)} /> },
        { key: "rule", label: t("Rule"), render: (r) => <><FieldChip code={r.check_id} description={r.name} /> <Mod code={r.module} /></> },
        { key: "field", label: t("Field"), render: (r) => fieldChip(r.field) },
        { key: "aff", label: t("Records"), end: true, render: (r) => `${n0(r.affected)}${r.total ? ` / ${n0(r.total)}` : ""}` },
        { key: "fix", label: t("Auto fix"), end: true, render: (r) => pc(r.auto_fix_pct) },
        { key: "cost", label: t("Cost at risk"), end: true, render: (r) => money(r.money.cost_at_risk, r.money.currency || cur) },
        { key: "why", label: t("Why"), render: (r) => (r.why.origin.top ? t("Mostly from {top}", { top: r.why.origin.top }) : t("n/a")) },
        { key: "go", label: t("Action"), render: (r) => (r.action.kind === "merge" || r.action.kind === "across" ? <Button variant="ghost" href="/mdm/match">{t("Review matches")}</Button> : <Button variant="ghost" href={`/o/_/${r.module.replace(/_/g, "-")}`}>{t("Open the object")}</Button>) },
      ]} />
    </Gate>
  );
}

function Causes() {
  const q = useQ("causes", getCauseClusters);
  const rows = q.data?.clusters ?? [];
  const [open, setOpen] = useState<{ rule: string; run: string } | null>(null);
  return (
    <Gate q={q} empty={rows.length === 0} emptyHeading={t("No root causes found")} emptyBody={t("Causes group failing rules that share a field and a likely origin.")}>
      <Tbl id="root-cause-clusters" label={t("Root cause clusters")} rows={rows} rowKey={(r) => r.key} cols={[
        { key: "sev", label: t("Severity"), render: (r) => <SeverityPill sev={sevOf(r.severity)} label={sevLabel(r.severity)} /> },
        { key: "mod", label: t("Object"), render: (r) => <Mod code={r.module} /> },
        { key: "field", label: t("Field"), render: (r) => fieldChip(r.table && r.field ? `${r.table}.${r.field}` : r.field) },
        { key: "rules", label: t("Rules"), render: (r) => r.rules.map((c) => <FieldChip key={c} code={c} description={r.dimension ?? ""} />) },
        { key: "rec", label: t("Records"), end: true, render: (r) => `${r.records_estimated ? "~" : ""}${n0(r.records)}` },
        { key: "fix", label: t("Auto fix"), end: true, render: (r) => pc(r.auto_fix_pct) },
        { key: "origin", label: t("Origin"), render: (r) => (typeof r.origin === "string" ? r.origin : r.origin?.top ?? t("n/a")) },
        { key: "from", label: t("Where from"), render: (r) => (r.version_id && r.rules[0]
          ? <Button variant="ghost" onClick={() => setOpen({ rule: r.rules[0], run: r.version_id ?? "" })}>{t("Where from")}</Button> : t("n/a")) },
      ]} />
      <Sheet open={open != null} onClose={() => setOpen(null)} label={t("Where this came from")} closeLabel={t("Close")}>
        {open ? <WhereFrom versionId={open.run} checkId={open.rule} /> : null}
      </Sheet>
    </Gate>
  );
}

function Trends() {
  const q = useQ("trends", getTrends);
  const runs = q.data?.runs ?? [];
  const [pick, setPick] = useState<string | null>(null);
  const picked = runs.find((r) => r.version_id === pick);
  return (
    <Gate q={q} empty={runs.length === 0} emptyHeading={t("No runs to compare")} emptyBody={t("Trends need at least two measured runs.")}>
      <div className="b8-stack">
        <TrendArea label={t("Score by run")} emptyLabel={t("No score history")} points={runs.map((r) => ({ axis: day(r.run_at), title: r.label ?? "", value: r.composite }))}
          onSelect={(p) => setPick(runs.find((r) => day(r.run_at) === p.axis && (r.label ?? "") === p.title)?.version_id ?? null)} />
        {picked ? (
          <p className="mx-muted" data-testid="trend-pick">
            {t("{run} scored {score}, {fail} rules failing on {rec} records.", { run: picked.label ?? day(picked.run_at), score: n1(picked.composite), fail: n0(picked.failing_rules), rec: n0(picked.affected_records) })}{" "}
            <Button variant="ghost" href={`/run/${encodeURIComponent(picked.version_id)}`}>{t("Open the run")}</Button>
          </p>
        ) : <p className="mx-muted">{t("Select a point on the chart to see the run behind it.")}</p>}
        <Tbl id="runs" label={t("Runs")} rows={runs} rowKey={(r) => r.version_id} active={pick} cols={[
          { key: "run", label: t("Run"), render: (r) => <Link className="mx-link" href={`/run/${encodeURIComponent(r.version_id)}`} title={t("Open the run behind this row")}>{r.label ?? day(r.run_at)}</Link> },
          { key: "at", label: t("Date"), render: (r) => day(r.run_at) },
          { key: "score", label: t("Score"), end: true, render: (r) => n1(r.composite) },
          { key: "chg", label: t("Change"), end: true, render: (r) => n1(r.change) },
          { key: "fail", label: t("Failing rules"), end: true, render: (r) => n0(r.failing_rules) },
          { key: "aff", label: t("Affected records"), end: true, render: (r) => n0(r.affected_records) },
          { key: "fixed", label: t("Rules fixed"), end: true, render: (r) => n0(r.rules_fixed) },
          { key: "new", label: t("New rules failing"), end: true, render: (r) => n0(r.rules_new) },
        ]} />
      </div>
    </Gate>
  );
}

function Cleansing() {
  const q = useQ("cleansing", getCleansing);
  const ruleText = useRuleText();
  const c = q.data;
  return (
    <Gate q={q} empty={!c || c.steps.length === 0} emptyHeading={t("No cleansing pipeline yet")} emptyBody={t("It fills once failing records have proposed fixes.")}>
      {c ? (
        <div className="b8-grid">
          <Card title={t("From failing to fixed")}><BarList label={t("Cleansing steps")} items={c.steps.map((s) => ({ id: s.key, label: s.label, value: s.records, display: n0(s.records) }))} /></Card>
          <Card title={t("By object")}>
            <Tbl id="cleansing-by-object" label={t("Cleansing by object")} rows={c.by_module} rowKey={(r) => r.module} cols={[
              { key: "m", label: t("Object"), render: (r) => <Mod code={r.module} /> },
              { key: "f", label: t("Failing"), end: true, render: (r) => n0(r.failing) },
              { key: "p", label: t("Proposed"), end: true, render: (r) => n0(r.proposed) },
              { key: "h", label: t("High confidence"), end: true, render: (r) => n0(r.high) },
            ]} />
          </Card>
          <Card title={t("By rule")}>
            <Tbl id="cleansing-by-rule" label={t("Cleansing by rule")} rows={c.by_rule} rowKey={(r) => r.check_id} cols={[
              { key: "r", label: t("Rule"), render: (r) => <RuleFixLink id={r.check_id} text={ruleText(r.check_id)} /> },
              { key: "p", label: t("Proposed"), end: true, render: (r) => n0(r.proposed) },
              { key: "h", label: t("High confidence"), end: true, render: (r) => n0(r.high) },
              { key: "a", label: t("Applied"), end: true, render: (r) => n0(r.auto) },
            ]} />
          </Card>
        </div>
      ) : null}
    </Gate>
  );
}

/** A rule code with its text, linked to the fix ledger filtered to that rule. */
function RuleFixLink({ id, text }: { id: string; text?: string }) {
  const fx = useFixture();
  return (
    <a className="mx-link" data-testid="rule-fix-link" href={withFixture(`/work?seg=proposed&rule=${encodeURIComponent(id)}`, fx)} title={t("Fix the records this rule fails")}>
      <FieldChip code={id} description={text} />
    </a>
  );
}

function Impact() {
  const q = useQ("impact", getImpact);
  const ruleText = useRuleText();
  // The impact rows carry no currency; the overview reports the tenant's cost-model currency.
  const cur = useQ("overview", getOverview).data?.value_at_risk?.currency ?? null;
  const rows = q.data?.rows ?? [];
  const total = rows.reduce((a, r) => a + (r.value_at_risk ?? 0), 0);
  const blocked = rows.filter((r) => r.status === "blocked").length;
  return (
    <Gate q={q} empty={rows.length === 0} emptyHeading={t("No business impact mapped")} emptyBody={t("Impact shows which features a failing rule blocks.")}>
      <dl className="mx-tiles">
        <StatTile label={t("Total value at risk")} value={money(total, cur)} note={t("{n} features affected, {m} blocked", { n: n0(rows.length), m: n0(blocked) })} />
      </dl>
      <Card title={t("Where the value at risk comes from")}>
        <Waterfall label={t("Value at risk waterfall")} total={{ label: t("Total"), display: money(total, cur) }}
          items={Object.entries(rows.reduce<Record<string, number>>((a, r) => ({ ...a, [r.l1 ?? ""]: (a[r.l1 ?? ""] ?? 0) + (r.value_at_risk ?? 0) }), {}))
            .filter(([, v]) => v > 0).sort((a, b) => b[1] - a[1])
            .map(([l1, v]) => ({ id: l1, label: l1 ? labelText(l1) : t("Unassigned"), value: v, display: money(v, cur) }))} />
      </Card>
      <Tbl id="feature-impact" label={t("Feature impact")} rows={rows} rowKey={(r) => `${r.l1}/${r.feature}`} cols={[
        { key: "f", label: t("Feature"), render: (r) => r.feature },
        { key: "l1", label: t("Area"), render: (r) => labelText(r.l1) },
        { key: "s", label: t("Status"), render: (r) => <Badge {...statusBadge(r.status)} /> },
        { key: "rec", label: t("Records"), end: true, render: (r) => n0(r.record_count) },
        { key: "v", label: t("Value per record"), end: true, render: (r) => money(r.value_per_record, cur) },
        { key: "risk", label: t("Value at risk"), end: true, render: (r) => money(r.value_at_risk, cur) },
        { key: "rules", label: t("Causing rules"), render: (r) => (r.causing_rules ?? []).map((c) => (typeof c === "string" ? c : String((c as { check_id?: unknown })?.check_id ?? ""))).filter(Boolean).map((c) => <RuleFixLink key={c} id={c} text={ruleText(c)} />) },
      ]} />
      <ConfigImpact />
    </Gate>
  );
}

function Cost() {
  const q = useQ("cost", getProvenCost);
  const version = useWorkSummary().data?.version_id;
  const ruleText = useRuleText();
  const p = q.data;
  const [area, setArea] = useState<string | null>(null);
  const pickArea = (id: string) => setArea((a) => (a === id ? null : id));
  const rows = (p?.rows ?? []).filter((r) => area === null || r.l1 === area);
  return (
    <Gate q={q} empty={!p || p.rows.length === 0} emptyHeading={t("No proven cost yet")} emptyBody={t("Proven cost counts only documents that cost money because of bad data.")}>
      {p ? (
        <div className="b8-stack">
        <CostTiles p={p} />
        <Exposure versionId={version} />
        <div className="b8-grid">
          <Card title={t("Proven cost by area")}><BarList label={t("Cost by area")} onSelect={pickArea} selected={area} items={p.cost_by_l1.map((r) => ({ id: r.l1, label: r.l1, value: r.amount, display: money(r.amount, p.currency) }))} /></Card>
          <Card title={t("Value at risk by area")}><BarList label={t("Value at risk by area")} onSelect={pickArea} selected={area} items={p.value_at_risk_by_l1.map((r) => ({ id: r.l1, label: r.l1, value: r.value_at_risk, display: money(r.value_at_risk, p.currency) }))} /></Card>
          <Card title={t("What the cost is made of")} sub={area ? t("Only {area}. Select it again to show every area.", { area }) : t("Select an area above to see the measures behind it.")}>
            {rows.length === 0 ? <EmptyState heading={t("No measure in this area")} body={t("The cost for this area comes from no recorded measure.")} />
              : (
              <Tbl id="proven-cost" label={t("Proven cost")} rows={rows} rowKey={(r) => r.metric} cols={[
                { key: "m", label: t("Measure"), render: (r) => r.label },
                { key: "l1", label: t("Area"), render: (r) => r.l1 ?? t("No area recorded") },
                { key: "d", label: t("Documents"), end: true, render: (r) => n0(r.documents) },
                { key: "a", label: t("Amount"), end: true, render: (r) => money(r.amount, r.currency) },
                { key: "c", label: t("Rules"), render: (r) => r.check_ids.map((c) => <RuleFixLink key={c} id={c} text={ruleText(c)} />) },
              ]} />
              )}
          </Card>
        </div>
        </div>
      ) : null}
    </Gate>
  );
}

/** Totals above the cost charts: what bad data has cost, what it still puts at risk, how many documents and rules sit behind it. */
export function CostTiles({ p }: { p: ProvenCost }) {
  const cost = p.cost_by_l1.reduce((a, r) => a + r.amount, 0);
  const risk = p.value_at_risk_by_l1.reduce((a, r) => a + r.value_at_risk, 0);
  const docs = p.rows.reduce((a, r) => a + (r.documents ?? 0), 0);
  const rules = new Set(p.rows.flatMap((r) => r.check_ids)).size;
  const top = [...p.cost_by_l1].sort((a, b) => b.amount - a.amount)[0];
  return (
    <dl className="mx-tiles" aria-label={t("Cost summary")}>
      <StatTile label={t("Proven cost")} value={money(cost, p.currency)} note={top ? t("Largest in {area}, {amount}", { area: top.l1, amount: money(top.amount, p.currency) }) : t("No area carries cost yet")} />
      <StatTile label={t("Value at risk")} value={money(risk, p.currency)} note={t("Value tied to records that still fail")} />
      <StatTile label={t("Documents affected")} value={docs} note={t("Documents that cost money because of bad data")} />
      <StatTile label={t("Rules behind the cost")} value={rules} note={t("Distinct rules whose failures caused the cost")} />
    </dl>
  );
}

function Owners() {
  const q = useQ("owners", getOwners);
  const rows = q.data?.owners ?? [];
  return (
    <Gate q={q} empty={rows.length === 0} emptyHeading={t("No owners assigned")} emptyBody={t("Owners appear once findings are assigned to people.")}>
      <Tbl id="owners" label={t("Owners")} rows={rows} rowKey={(r) => r.owner} cols={[
        { key: "o", label: t("Owner"), render: (r) => r.owner },
        { key: "s", label: t("Score"), end: true, render: (r) => n1(r.score) },
        { key: "d", label: t("Change"), end: true, render: (r) => n1(r.delta) },
        { key: "open", label: t("Open items"), render: (r) => Object.entries(r.open_by_severity ?? {}).filter(([, n]) => n > 0).map(([s, n]) => <SeverityPill key={s} sev={sevOf(s)} label={`${sevLabel(s)} ${n0(n)}`} />) },
        { key: "fx", label: t("Fixed since baseline"), end: true, render: (r) => n0(r.fixed_since_baseline) },
        { key: "age", label: t("Oldest item, days"), end: true, render: (r) => n0(r.oldest_item_age_days) },
        { key: "dg", label: t("Digest"), render: (r) => r.digest ?? t("n/a") },
        { key: "last", label: t("Last sent"), render: (r) => day(r.last_sent) },
      ]} />
    </Gate>
  );
}

type Dqs = InsightOverview["dqs"];
/** The run's score with its change against the previous run as an arrowed delta. */
function ScoreTile({ dqs }: { dqs: Partial<Dqs> | null | undefined }) {
  const d = dqs?.delta;
  return (
    <StatTile label={t("Data quality score")} value={n1(dqs?.composite)}
      delta={deltaOf(d, t("{delta} since the last run", { delta: d == null ? "" : signed(d) }))}
      note={dqs?.previous == null ? t("First run, nothing to compare yet") : t("Previous run scored {n}", { n: n1(dqs.previous) })}
      bar={dqs?.composite ?? 0} barTone="pass" />
  );
}
function blockerDelta(b: InsightOverview["blockers"] | null | undefined) {
  if (!b || b.previous == null || b.count == null) return null;
  const c = b.count - b.previous;
  return deltaOf(c, t("{delta} since the last run", { delta: signed(c) }), false);
}

function Exec() {
  const q = useQ("exec", getExec);
  const head = useQ("overview", getOverview);
  const e = q.data;
  return (
    <Gate q={q} empty={!e || e.version_id === null} emptyHeading={t("No executive read yet")} emptyBody={t("It appears after the first measured run.")}>
      {e ? (
        <div className="b8-stack">
          {e.narrative ? <p className="b8-narr">{e.narrative}</p> : null}
          <dl className="mx-tiles">
            <ScoreTile dqs={{ ...head.data?.dqs, composite: e.composite }} />
            <StatTile label={t("Score ceiling")} value={n1(e.cap)} note={e.cap_reason ?? (e.cap == null ? t("No critical rule caps the score") : t("Critical rules hold the score at this ceiling"))} />
          </dl>
          <Card title={t("What holds the score down")}><Waterfall label={t("Score waterfall")} total={{ label: t("Points lost in total"), display: n1(e.waterfall.reduce((a, w) => a + Math.abs(w.y), 0)) }} items={e.waterfall.map((w) => ({ id: w.x, label: w.l1 && w.l1 !== w.x ? `${labelText(w.l1)}, ${w.x}` : labelText(w.x), value: Math.abs(w.y), display: `-${n1(Math.abs(w.y))}` }))} /></Card>
        </div>
      ) : null}
    </Gate>
  );
}

function FeedbackBar({ surface, runId }: { surface: string; runId?: string }) {
  const toast = useToast();
  const [sent, setSent] = useState<string | null>(null);
  const vote = (v: "up" | "down") => {
    submitInsightFeedback({ surface, run_id: runId, vote: v })
      .then(() => { setSent(surface); toast(t("Thanks, your feedback is saved.")); })
      .catch(() => toast(t("The feedback could not be sent.")));
  };
  return (
    <div className="b8-feedback">
      <span>{t("Was this useful?")}</span>
      <Button variant="ghost" onClick={() => vote("up")} disabled={sent === surface} title={sent === surface ? t("Your answer is already sent.") : undefined}>{t("Yes")}</Button>
      <Button variant="ghost" onClick={() => vote("down")} disabled={sent === surface} title={sent === surface ? t("Your answer is already sent.") : undefined}>{t("No")}</Button>
    </div>
  );
}

export function InsightsScreen({ set = "findings" }: { set?: InsightSet }) {
  useInterfaceLang();
  const crumbs = useCrumbs();
  const items = tabItems(set);
  const [tab, setTab] = useState<TabId>(items[0].id);
  const label = items.find((i) => i.id === tab)?.label ?? "";
  const ov = useQ("overview", getOverview);
  useAletheiaScope({
    key: `insights/${tab}`,
    label: t("Asking about insights, {tab}", { tab: label }),
    suggestions: [t("What should I fix first?"), t("Why did the score move?"), t("Where is the most money at risk?"), t("Which owner needs help?")],
    context: ov.data?.version_id ? { version_id: ov.data.version_id } : undefined,
  });
  return (
    <div className="b8-page">
      {set === "findings"
        ? <PageHeader crumbs={crumbs("insights")} title={t("Insights")} context={t("What Aletheia found in your data and where it is getting worse.")} tabs={<InsightsNav here="insights" />} />
        : <PageHeader crumbs={crumbs("insights", t("Cost and owners"))} title={t("Cost and owners")} context={t("What bad data costs, what cleaning saved and who owns the fix.")} tabs={<InsightsNav here="money" />} />}
      {set === "findings" && <Briefing />}
      {set === "findings" && <InsightsBoard />}
      <Tabs idBase="b8-ins" label={t("Insight views")} items={items} value={tab} onChange={(id) => setTab(id as TabId)} />
      <div id={`b8-ins-panel-${tab}`} role="tabpanel" aria-labelledby={`b8-ins-tab-${tab}`} className="b8-stack">
        {tab === "overview" ? <Overview /> : null}
        {tab === "rules" ? <Rules /> : null}
        {tab === "causes" ? <Causes /> : null}
        {tab === "trends" ? <Trends /> : null}
        {tab === "cleansing" ? <Cleansing /> : null}
        {tab === "impact" ? <Impact /> : null}
        {tab === "impact" ? <MoneyCard /> : null}
        {tab === "cost" ? <Cost /> : null}
        {tab === "owners" ? <Owners /> : null}
        {tab === "duplicates" ? <Rules filter={(f) => f.action.kind === "merge" || f.action.kind === "across"} /> : null}
        {tab === "exec" ? <Exec /> : null}
        <FeedbackBar key={tab} surface={tab} runId={ov.data?.version_id ?? undefined} />
      </div>
    </div>
  );
}
