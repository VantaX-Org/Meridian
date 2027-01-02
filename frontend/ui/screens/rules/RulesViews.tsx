"use client";

import "./rules.css";
import { useState } from "react";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { t } from "@/lib/v2/i18n";
import { roleReason } from "@/lib/permissions";
import { formatModuleName } from "@/lib/format";
import { describeField } from "@/lib/v2/sap-fields";
import { approveLearned, dryRunDraft, mineFixes, publishDraft, rejectLearned, type RuleDraft } from "@/lib/api/v2/object";
import { deleteDraft } from "@/lib/api/v2/rulelib";
import { approveProposedRule, rejectProposedRule } from "@/lib/api/v2/match-rules";
import { approveFix, approveFixes, rejectFix, startFixBulk } from "@/lib/api/v2/fix-drafts";
import { fixKindText, noFixText, valuesFrom } from "@/ui/screens/work/findingIntel";
import { applyPolicyPack, clearPolicyGate, setPolicyGate, unapplyPolicyPack, type PolicyClass, type PolicySeverity } from "@/lib/api/v2/step10";
import { ActionMenu, Button, Card, Chip, Confirm, DataTable, EmptyState, ErrorState, Field, FieldChip, Select, SeverityPill, Skeleton, StatTile, YamlView, useSheet, type Column } from "@/ui/kit";
import type { Severity } from "@/ui/kit/SeverityStrip";
import { compactCount, pct, sevLabel } from "./format";
import { whole } from "@/lib/v2/format";
import { DraftReview } from "./DraftReview";
import { LearnedReview } from "./LearnedReview";
import { GateCell } from "./GateChip";
import { OverridesCard } from "./RuleW5Cards";
import { useGate } from "./gateQueries";
import { TIP_REVIEW_FIRST } from "./gateText";
import { reviewOf409 } from "@/lib/api/v2/rule-gate";
import { useCan } from "@/ui/screens/admin/common";
import { useAccuracy, useAct, useAllDrafts, useCoverage, useFixBulk, useFixCoverage, useFixDrafts, useLearnedAll, usePacks, useProposed, useRuleCoverageMatrix, useRuleHitHistory, useRuleNames, useScenarios } from "./queries";
import { DIMENSIONS } from "@/lib/api/v2/types";
import { PackEvidence } from "./PackEvidence";
import { FixQuality } from "./FixQuality";
import { formatDate } from "@/lib/format";
import { useVersionsPage } from "@/lib/v2/runs-queries";

const mod = (m: string) => formatModuleName(m);
const sev = (s: string | null | undefined) => <SeverityPill sev={(s ?? "info") as Severity} label={sevLabel(s)} />;
const field = (f: string) => <FieldChip code={f} description={describeField(f) ?? undefined} />;

function Load({ q, children }: { q: { isLoading: boolean; isError: boolean; refetch: () => unknown }; children: React.ReactNode }) {
  if (q.isLoading) return <Skeleton lines={5} label={t("Loading")} />;
  if (q.isError) return <ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  return <>{children}</>;
}

/** Rules generated or proposed for review: dry run, publish, delete. */
export function DraftsView() {
  const fx = useFixture();
  const q = useAllDrafts();
  const [shown, setShown] = useState<string | null>(null);
  const [review, setReview] = useState<RuleDraft | null>(null);
  const [result, setResult] = useState<Record<string, string>>({});
  const [gone, setGone] = useState<RuleDraft | null>(null);
  const dry = useAct(async (d: RuleDraft) => {
    const r = await dryRunDraft(d);
    setResult((x) => ({ ...x, [d.id]: r.evaluated ? t("{n} of {m} records fail", { n: compactCount(r.hits), m: compactCount(r.population) }) : r.reason }));
  }, () => t("Dry run done"));
  const gate = useGate();
  const sheet = useSheet();
  const pub = useAct(async (id: string) => {
    try { return await publishDraft(id); } catch (e) {
      const r = reviewOf409(e);
      if (r) { sheet.open("rule-gate-review", { id: r.id }); throw new Error(TIP_REVIEW_FIRST()); }
      if ((e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail === "intent_check_required") throw new Error(t("Check the meaning of the rule first"));
      throw e;
    }
  }, () => t("Rule published"));
  const del = useAct((id: string) => deleteDraft(id), () => t("Draft deleted"));
  const author = useCan()("manage_rules");
  const rows = q.data ?? [];
  const cols: Column<RuleDraft>[] = [
    { key: "rule", label: t("Rule"), render: (d) => <FieldChip code={d.proposed_rule.id ?? d.id} description={d.proposed_rule.message ?? undefined} /> },
    { key: "mod", label: t("Object"), render: (d) => mod(d.domain.replace(/^dq_rule:/, "")), sort: (d) => d.domain },
    { key: "field", label: t("Field"), render: (d) => (d.proposed_rule.field ? field(d.proposed_rule.field) : "") },
    { key: "sev", label: t("Severity"), render: (d) => sev(d.proposed_rule.severity) },
    { key: "res", label: t("Dry run"), render: (d) => result[d.id] ?? "" },
    ...(gate.available ? [{ key: "gate", label: t("Sample review"), render: (d: RuleDraft) => <GateCell review={gate.find("authored", d.id)} source="authored" sourceRef={d.id} /> }] : []),
    { key: "act", label: t("Actions"), render: (d) => (
      <span className="mx-rules-row">
        <Button variant="ghost" onClick={() => setShown(shown === d.id ? null : d.id)}>{t("Show rule")}</Button>
        <Button variant="ghost" onClick={() => setReview(d)}>{t("Review")}</Button>
        <Button variant="ghost" disabled={!author || dry.isPending} title={dry.isPending ? t("Wait for the last action to finish.") : !author ? roleReason("manage_rules") : undefined} onClick={() => dry.mutate(d)}>{t("Try it on the data")}</Button>
        <Button variant="secondary" disabled={!author || pub.isPending || gate.blocks(gate.find("authored", d.id))} title={pub.isPending ? t("Wait for the last action to finish.") : !author ? roleReason("manage_rules") : gate.blocks(gate.find("authored", d.id)) ? TIP_REVIEW_FIRST() : undefined} onClick={() => pub.mutate(d.id)}>{t("Publish")}</Button>
        <ActionMenu label={t("More actions")} items={[{ id: "del", label: t("Delete"), danger: true, disabled: !author || del.isPending, title: del.isPending ? t("Wait for the last action to finish.") : !author ? roleReason("manage_rules") : undefined, onClick: () => setGone(d) }]} />
      </span>
    ) },
  ];
  const open = rows.find((d) => d.id === shown);
  return (
    <Load q={q}>
      {rows.length ? (
        <>
          <DataTable columns={cols} rows={rows} rowKey={(d) => d.id} label={t("Draft rules")} />
          <DraftReview draft={review} onClose={() => setReview(null)} />
          <Confirm open={gone !== null} danger title={t("Delete the draft rule {id}", { id: gone?.proposed_rule.id ?? gone?.id ?? "" })}
            confirmLabel={t("Delete the draft")} cancelLabel={t("Cancel")}
            onConfirm={() => { const g = gone; setGone(null); if (g) del.mutate(g.id); }} onCancel={() => setGone(null)}>
            {gone?.proposed_rule.message ?? t("The draft is gone for good. Published rules are not touched.")}
          </Confirm>
          {open ? <Card title={open.proposed_rule.id ?? open.id} sub={open.rationale ?? undefined}><YamlView label={t("Rule definition")} text={JSON.stringify(open.proposed_rule, null, 2)} /></Card> : null}
        </>
      ) : <EmptyState heading={t("No draft rules")} body={t("Write a rule or let Aletheia propose one; it waits here for review.")} action={<Button variant="primary" href={withFixture("/rules/dry-run", fx)}>{t("Write a rule")}</Button>} />}
    </Load>
  );
}

/** Rules mined from the data and from stewards' fixes, plus rules the matching engine proposes. */
export function LearnedView({ modules }: { modules: string[] }) {
  const results = useLearnedAll(modules);
  const prop = useProposed();
  const gate = useGate();
  const sheet = useSheet();
  const ok = useAct(async (a: { id: string; s: "high" | "medium" }) => {
    try { return await approveLearned(a.id, a.s); } catch (e) {
      const r = reviewOf409(e);
      if (r) { sheet.open("rule-gate-review", { id: r.id }); throw new Error(TIP_REVIEW_FIRST()); }
      throw e;
    }
  }, () => t("Learned rule approved"));
  const no = useAct((id: string) => rejectLearned(id), () => t("Learned rule rejected"));
  const mine = useAct(() => mineFixes(), () => t("Stewards' fixes mined. New rules wait for review."));
  const can = useCan();
  const canMine = can("manage_rules");
  const canLearn = can("approve") || can("review_ai_rules");
  const canReview = can("review_ai_rules");
  const [rev, setRev] = useState<{ id: string; module: string } | null>(null);
  const pOk = useAct((id: string) => approveProposedRule(id), () => t("Proposed rule approved"));
  const pNo = useAct((id: string) => rejectProposedRule(id, t("Not useful")), () => t("Proposed rule rejected"));
  const rows = results.flatMap((r) => r.data ?? []).filter((p) => p.status === "pending");
  const cols: Column<(typeof rows)[number]>[] = [
    { key: "field", label: t("Field"), render: (p) => field(p.field) },
    { key: "mod", label: t("Object"), render: (p) => mod(p.module), sort: (p) => p.module },
    { key: "kind", label: t("Kind"), render: (p) => p.kind.replace(/_/g, " ") },
    { key: "src", label: t("Learned from"), render: (p) => (p.source === "fixes" ? t("Stewards' fixes") : t("The data")) },
    { key: "conf", label: t("Confidence"), render: (p) => pct(p.confidence), sort: (p) => p.confidence, align: "end" },
    { key: "sup", label: t("Rows backing it"), render: (p) => compactCount(p.support_rows), sort: (p) => p.support_rows, align: "end" },
    { key: "vio", label: t("Rows breaking it"), render: (p) => compactCount(p.violations), sort: (p) => p.violations, align: "end" },
    ...(gate.available ? [{ key: "gate", label: t("Sample review"), render: (p: (typeof rows)[number]) => <GateCell review={gate.find("learned", p.id)} source="learned" sourceRef={p.id} /> }] : []),
    { key: "act", label: t("Actions"), render: (p) => (
      <span className="mx-rules-row">
        <Button variant="ghost" onClick={() => setRev({ id: p.id, module: p.module })}>{t("Review")}</Button>
        <Button variant="secondary" disabled={!canLearn || ok.isPending || gate.blocks(gate.find("learned", p.id))} title={ok.isPending ? t("Wait for the last action to finish.") : !canLearn ? roleReason("review_ai_rules") : gate.blocks(gate.find("learned", p.id)) ? TIP_REVIEW_FIRST() : undefined} onClick={() => ok.mutate({ id: p.id, s: "medium" })}>{t("Approve as a rule")}</Button>
        <Button variant="ghost" disabled={!(canLearn || canMine) || no.isPending} title={no.isPending ? t("Wait for the last action to finish.") : !(canLearn || canMine) ? roleReason("review_ai_rules") : undefined} onClick={() => no.mutate(p.id)}>{t("Reject")}</Button>
      </span>
    ) },
  ];
  const prules = prop.data?.rules ?? [];
  return (
    <div className="mx-col">
      <Card title={t("Learned from the data and from fixes")} sub={t("{n} waiting for review", { n: rows.length })}
        action={<Button variant="secondary" disabled={!canMine || mine.isPending} title={canMine ? undefined : t("You need the manage rules permission to mine fixes.")} onClick={() => mine.mutate(undefined)}>{t("Mine stewards' fixes")}</Button>}>
        {canMine ? null : <p className="mx-muted">{t("You need the manage rules permission to mine fixes.")}</p>}
        {results.some((r) => r.isLoading) ? <Skeleton lines={4} label={t("Loading")} /> : rows.length
          ? <DataTable columns={cols} rows={rows} rowKey={(p) => p.id} label={t("Learned rules")} />
          : <EmptyState heading={t("Nothing learned yet")} body={t("Rules the engine mines from clean data and from stewards' fixes appear here.")} />}
      </Card>
      <Card title={t("Proposed by Aletheia")} sub={t("{n} waiting for review", { n: prules.length })}>
        <Load q={prop}>
          {prules.length ? (
            <DataTable
              columns={[
                { key: "field", label: t("Field"), render: (r: (typeof prules)[number]) => (r.proposed_rule.field ? field(r.proposed_rule.field) : r.id) },
                { key: "dom", label: t("Object"), render: (r) => mod(r.domain.replace(/^dq_rule:|^match:/, "")) },
                { key: "why", label: t("Why"), render: (r) => r.rationale },
                { key: "n", label: t("Corrections backing it"), render: (r) => compactCount(r.supporting_correction_count), align: "end" },
                { key: "act", label: t("Actions"), render: (r) => (
                  <span className="mx-rules-row">
                    <Button variant="secondary" disabled={!canReview || pOk.isPending} title={pOk.isPending ? t("Wait for the last action to finish.") : !canReview ? roleReason("review_ai_rules") : undefined} onClick={() => pOk.mutate(r.id)}>{t("Approve")}</Button>
                    <Button variant="ghost" disabled={!canReview || pNo.isPending} title={pNo.isPending ? t("Wait for the last action to finish.") : !canReview ? roleReason("review_ai_rules") : undefined} onClick={() => pNo.mutate(r.id)}>{t("Reject")}</Button>
                  </span>
                ) },
              ]}
              rows={prules}
              rowKey={(r) => r.id}
              label={t("Proposed rules")}
            />
          ) : <EmptyState heading={t("No proposals")} body={t("Aletheia proposes rules from the corrections stewards make.")} />}
        </Load>
      </Card>
      <LearnedReview target={rev} onClose={() => setRev(null)} />
    </div>
  );
}

const SCENARIOS = ["new_implementation", "system_conversion", "selective_transition", "carve_out"] as const;
const scenarioName = (s: string) => (s === "new_implementation" ? t("New implementation") : s === "system_conversion" ? t("System conversion") : s === "selective_transition" ? t("Selective transition") : t("Carve-out"));

const THIN = 5; // api/services/rule_coverage.py: a cell with 1 to 4 rules is thin
const dimName = (k: string) => DIMENSIONS.find((d) => d.key === k)?.label ?? k;

/** GET /rules/coverage: rules per object and DAMA dimension, with thin and empty cells called out. */
export function CoverageMatrixCard() {
  const q = useRuleCoverageMatrix();
  const m = q.data;
  type Row = NonNullable<typeof m>["objects"][number];
  const cell = (n: number) => <span className="mx-num" title={n === 0 ? t("No rule for this dimension") : n < THIN ? t("Thin: fewer than {n} rules", { n: THIN }) : t("{n} rules", { n })}>{n === 0 ? "0" : n < THIN ? `${n} ${t("thin")}` : compactCount(n)}</span>;
  return (
    <Card title={t("Rules by object and dimension")} sub={t("Each cell counts the rules of one object for one DAMA dimension; thin cells have fewer than five")}>
      <Load q={q}>
        {m ? (
          <>
            <dl className="mx-tiles">
              <StatTile label={t("Rules")} value={m.totals.rules} note={t("{n} enabled", { n: m.totals.enabled })} />
              <StatTile label={t("Objects")} value={m.totals.objects} note={t("Objects with at least one rule")} />
              <StatTile label={t("Thin cells")} value={m.totals.thin_cells} note={t("Object and dimension pairs with fewer than five rules")} />
              <StatTile label={t("Never run")} value={m.totals.never_run} note={t("Rules no run has measured yet")} />
            </dl>
            <DataTable
              columns={[
                { key: "m", label: t("Object"), render: (r: Row) => mod(r.module), sort: (r) => r.module },
                ...m.dimensions.map((d) => ({ key: d, label: dimName(d), render: (r: Row) => cell(r.by_dimension[d] ?? 0), sort: (r: Row) => r.by_dimension[d] ?? 0, align: "end" as const })),
                { key: "t", label: t("Total"), render: (r: Row) => compactCount(r.total), sort: (r: Row) => r.total, align: "end" as const },
              ]}
              rows={m.objects}
              rowKey={(r) => r.module}
              label={t("Rules by object and dimension")}
            />
          </>
        ) : null}
      </Load>
    </Card>
  );
}

/** GET /rules/history: how often each rule of one object fired over the recent runs, newest first. */
export function HitHistoryCard({ modules }: { modules: string[] }) {
  const runs = useVersionsPage({ limit: 20 });
  const runRows = runs.data?.versions ?? [];
  const [run, setRun] = useState("");
  const [module, setModule] = useState("");
  const runId = run || runRows[0]?.id || "";
  const mod0 = module || modules[0] || "";
  const q = useRuleHitHistory(runId || null, mod0 || null);
  const hist = q.data?.history ?? {};
  const ids = Object.keys(hist);
  const names = useRuleNames(ids);
  const cols = (hist[ids[0]] ?? []).map((h) => ({ id: h.version_id, at: h.run_at }));
  type Row = { id: string; runs: (typeof hist)[string] };
  const rows: Row[] = ids.map((id) => ({ id, runs: hist[id] }));
  return (
    <Card title={t("Hit rate history")} sub={t("The share of records each rule flagged in the recent runs, newest first")}>
      <div className="mx-rules-row">
        <Field label={t("From run")}><Select value={runId} onChange={(e) => setRun(e.target.value)} options={runRows.map((r) => ({ value: r.id, label: r.label ?? `${t("Run")} ${r.run_number ?? ""} (${formatDate(r.run_at, "date")})` }))} /></Field>
        <Field label={t("Object")}><Select value={mod0} onChange={(e) => setModule(e.target.value)} options={modules.map((m) => ({ value: m, label: `${m} ${mod(m)}` }))} /></Field>
      </div>
      {runId && mod0 ? (
        <Load q={q}>
          {rows.length ? (
            <DataTable
              columns={[
                { key: "r", label: t("Rule"), render: (r: Row) => <FieldChip code={r.id} description={names.data?.names[r.id] ?? undefined} />, sort: (r) => r.id },
                { key: "s", label: t("Severity"), render: (r: Row) => sev(r.runs[0]?.severity) },
                ...cols.map((c, i) => ({ key: c.id, label: formatDate(c.at, "date"), render: (r: Row) => <span className="mx-num">{pct(r.runs[i]?.hit_rate)}</span>, sort: (r: Row) => r.runs[i]?.hit_rate ?? 0, align: "end" as const })),
              ]}
              rows={rows}
              rowKey={(r) => r.id}
              label={t("Hit rate history")}
            />
          ) : <EmptyState heading={t("No rule of this object fired in these runs")} body={t("Pick another object or an earlier run.")} />}
        </Load>
      ) : <EmptyState heading={t("No run yet")} body={t("Hit rates appear after the first run.")} />}
    </Card>
  );
}

/** Rule coverage per object, how right the rules are against injected errors, and what each migration path needs. */
export function CoverageView({ modules }: { modules: string[] }) {
  const cov = useCoverage(modules);
  const acc = useAccuracy();
  const [scenario, setScenario] = useState<(typeof SCENARIOS)[number]>("new_implementation");
  const sc = useScenarios(scenario);
  const covRows = cov.flatMap((c) => (c.data ? [c.data] : []));
  const accRows = acc.data?.rules ?? [];
  const scenarioInfo = sc.data?.scenarios.find((s) => s.id === scenario);
  const scRules = sc.data?.rules ?? [];
  return (
    <div className="mx-col">
      <CoverageMatrixCard />
      <OverridesCard />
      <HitHistoryCard modules={modules} />
      <Card title={t("Coverage by object")} sub={t("Rules per object and how many have never run")}>
        {cov.some((c) => c.isLoading) && !covRows.length ? <Skeleton lines={5} label={t("Loading")} /> : (
          <DataTable
            columns={[
              { key: "m", label: t("Object"), render: (c: (typeof covRows)[number]) => mod(c.module), sort: (c) => c.module },
              { key: "r", label: t("Rules"), render: (c) => compactCount(c.totals.rules), sort: (c) => c.totals.rules, align: "end" },
              { key: "n", label: t("Never run"), render: (c) => compactCount(c.totals.never_run), sort: (c) => c.totals.never_run, align: "end" },
              { key: "v", label: t("Views"), render: (c) => compactCount(c.totals.views), sort: (c) => c.totals.views, align: "end" },
              { key: "t", label: t("Tables"), render: (c) => compactCount(c.totals.tables), sort: (c) => c.totals.tables, align: "end" },
              { key: "d", label: t("By dimension"), render: (c) => Object.entries(c.object.by_dimension).map(([k, v]) => `${k} ${String(v)}`).join(", ") },
            ]}
            rows={covRows}
            rowKey={(c) => c.module}
            label={t("Coverage by object")}
          />
        )}
      </Card>
      <Card title={t("Accuracy against injected errors")} sub={acc.data?.method}>
        <Load q={acc}>
          {accRows.length ? (
            <DataTable
              columns={[
                { key: "r", label: t("Rule"), render: (r: (typeof accRows)[number]) => <FieldChip code={r.rule_id} description={r.check_class} /> },
                { key: "m", label: t("Object"), render: (r) => (r.module ? mod(r.module) : t("n/a")), sort: (r) => r.module ?? "" },
                { key: "p", label: t("Precision"), render: (r) => pct(r.precision), sort: (r) => r.precision, align: "end" },
                { key: "c", label: t("Recall"), render: (r) => pct(r.recall), sort: (r) => r.recall, align: "end" },
                { key: "f", label: t("F1"), render: (r) => pct(r.f1), sort: (r) => r.f1, align: "end" },
                { key: "i", label: t("Errors injected"), render: (r) => compactCount(r.injected), align: "end" },
              ]}
              rows={accRows}
              rowKey={(r) => r.rule_id}
              label={t("Rule accuracy")}
            />
          ) : <EmptyState heading={t("No accuracy run yet")} body={t("Accuracy appears after a benchmark run injects known errors.")} />}
        </Load>
      </Card>
      <Card title={t("What each migration path needs")} sub={scenarioInfo?.description}>
        <div className="mx-rules-row" role="group" aria-label={t("Migration path")}>
          {SCENARIOS.map((s) => <Chip key={s} selected={s === scenario} onClick={() => setScenario(s)}>{scenarioName(s)}</Chip>)}
        </div>
        <Load q={sc}>
          {scenarioInfo ? (
            <dl className="mx-tiles">
              <StatTile label={t("Required")} value={scenarioInfo.counts.required} note={t("Rules this path must pass")} />
              <StatTile label={t("Recommended")} value={scenarioInfo.counts.recommended} note={t("Rules worth passing for this path")} />
              <StatTile label={t("Not applicable")} value={scenarioInfo.counts.not_applicable} note={t("Rules this path skips")} />
              <StatTile label={t("Blocking")} value={scenarioInfo.blocking} note={t("Rules that stop this path")} />
            </dl>
          ) : null}
          {scRules.length ? (
            <DataTable
              columns={[
                { key: "r", label: t("Rule"), render: (r: (typeof scRules)[number]) => <FieldChip code={r.id} description={r.message ?? undefined} /> },
                { key: "m", label: t("Object"), render: (r) => mod(r.module), sort: (r) => r.module },
                { key: "f", label: t("Field"), render: (r) => (r.field ? field(r.field) : t("n/a")) },
                { key: "a", label: t("S/4HANA area"), render: (r) => r.s4_area },
                { key: "i", label: t("Impact"), render: (r) => r.impact_note },
              ]}
              rows={scRules}
              rowKey={(r) => r.id}
              label={t("Rules needed by this path")}
            />
          ) : null}
        </Load>
      </Card>
    </div>
  );
}

/** Regulatory and policy packs: apply one and its rules measure against the authority. */
export function PacksView() {
  const q = usePacks();
  const on = useAct((id: string) => applyPolicyPack(id), () => t("Pack applied"));
  const off = useAct((id: string) => unapplyPolicyPack(id), () => t("Pack removed"));
  const gate = useAct(({ pack, cls, min }: { pack: string; cls: string; min: PolicySeverity | "" }) => (min ? setPolicyGate(pack, cls, min) : clearPolicyGate(pack, cls)),
    () => t("Submit gate saved"));
  const author = useCan()("manage_rules");
  const [gone, setGone] = useState<{ id: string; name: string; authority: string } | null>(null);
  const packs = q.data?.packs ?? [];
  const gateOptions = [{ value: "", label: t("Does not block") }, ...(["critical", "high", "medium", "low"] as const).map((s) => ({ value: s, label: t("Blocks at {severity} and above", { severity: sevLabel(s) }) }))];
  const classCols = (packId: string, applied: boolean): Column<PolicyClass>[] => [
    { key: "c", label: t("Class"), render: (c) => <span className="mx-col"><strong>{c.label}</strong><span className="mx-muted">{c.authority}</span></span>, sort: (c) => c.label },
    { key: "f", label: t("Fields"), render: (c) => <span className="mx-rules-row">{c.fields.map((f) => <span key={f}>{field(f)}</span>)}</span> },
    { key: "p", label: t("Pass rate"), render: (c) => pct(c.pass_rate), sort: (c) => c.pass_rate ?? -1 },
    { key: "g", label: t("Change requests"), render: (c) => (
      <Select aria-label={t("Submit gate for {label}", { label: c.label })} disabled={!applied || gate.isPending} title={gate.isPending ? t("Wait for the last action to finish.") : !applied ? t("Apply the pack first.") : undefined}
        value={c.gate?.min_severity ?? ""} options={gateOptions}
        onChange={(e) => gate.mutate({ pack: packId, cls: c.id, min: e.target.value as PolicySeverity | "" })} />
    ) },
  ];
  return (
    <Load q={q}>
      {packs.length ? (
        <div className="mx-col">
          {packs.map((p) => (
            <Card
              key={p.id}
              title={p.name}
              sub={p.authority}
              action={p.applied
                ? <ActionMenu label={t("More actions")} items={[{ id: "del", label: t("Remove the pack"), danger: true, disabled: !author || off.isPending, title: off.isPending ? t("Wait for the last action to finish.") : !author ? roleReason("manage_rules") : undefined, onClick: () => setGone({ id: p.id, name: p.name, authority: p.authority }) }]} />
                : <Button variant="secondary" title={t("Apply {name}: its classes count as policy breaches from now on", { name: p.name })} disabled={!author || on.isPending} onClick={() => on.mutate(p.id)}>{t("Apply the pack")}</Button>}
            >
              <p className="mx-muted">{p.description}</p>
              <dl className="mx-tiles">
                <StatTile label={t("Fields classified")} value={compactCount(p.coverage.fields_classified)} note={t("Fields the pack classifies")} />
                <StatTile label={t("Rules measured")} value={`${compactCount(p.coverage.rules_measured)} / ${compactCount(p.coverage.rules_evidencing)}`} note={t("Measured of the rules that give evidence")} />
                <StatTile label={t("Failing records")} value={compactCount(p.coverage.failing_records)} note={t("Records failing the pack rules")} />
                <StatTile label={t("Classes breached")} value={compactCount(p.coverage.classes_breached)} note={t("Classes with a failing rule")} />
              </dl>
              {p.classes?.length ? (
                <DataTable label={t("Classes of {name}", { name: p.name })} rows={p.classes} rowKey={(c) => c.id} height={240} rowHeight={48} columns={classCols(p.id, p.applied)} />
              ) : null}
              <PackEvidence packId={p.id} name={p.name} />
            </Card>
          ))}
          <Confirm open={gone !== null} danger title={t("Remove the pack {name}", { name: gone?.name ?? "" })}
            confirmLabel={t("Remove the pack")} cancelLabel={t("Cancel")}
            onConfirm={() => { const g = gone; setGone(null); if (g) off.mutate(g.id); }} onCancel={() => setGone(null)}>
            {t("Its rules stop measuring against {authority}. You can apply the pack again later.", { authority: gone?.authority ?? "" })}
          </Confirm>
        </div>
      ) : <EmptyState heading={t("No policy packs")} body={t("Add a policy pack to group rules for a team.")} />}
    </Load>
  );
}

/** Fixes for failing rules and move checks: coverage per object, a bulk drafting run, and the drafts, each verified on
 * the failing records and decided by a second person (four eyes). Approved steps act as the rule's auto_fix; nothing
 * reaches SAP except through the load's live-write gate. */
export function FixDraftsView({ fixture }: { fixture: boolean }) {
  const q = useFixDrafts();
  const covQ = useFixCoverage();
  const bulk = useFixBulk();
  const cov = covQ.data?.modules ?? [];
  const ok = useAct((id: string) => approveFix(id), () => t("Fix approved"));
  const no = useAct((id: string) => rejectFix(id), () => t("Fix rejected"));
  const many = useAct((ids: string[]) => approveFixes(ids), () => t("Approvals sent. Drafts you asked for yourself stay waiting for a second person."));
  const start = useAct(() => startFixBulk(), () => t("Drafting started. Drafts appear here as each object finishes."));
  const author = useCan()("manage_rules");
  const [keys, setKeys] = useState<string[]>([]);
  const rows = q.data?.drafts ?? [];
  const total = cov.reduce((a, c) => ({ rules: a.rules + c.rules, explicit: a.explicit + (c.explicit ?? 0), implicit: a.implicit + (c.implicit ?? 0), derived: a.derived + (c.derived ?? 0), executable: a.executable + (c.executable ?? c.with_fix) }),
    { rules: 0, explicit: 0, implicit: 0, derived: 0, executable: 0 });
  const share = (n: number) => (total.rules ? n / total.rules : 0);
  const pctOf = (n: number, d: number) => (d ? `${Math.round((n / d) * 1000) / 10}%` : "0%");
  const topReason = (c: (typeof cov)[number]) => Object.entries(c.no_fix ?? {}).sort((a, b) => b[1] - a[1])[0];
  const run = bulk.data;
  const sums = (run?.modules ?? []).reduce((a, m) => ({ failing: a.failing + m.failing, drafted: a.drafted + m.drafted, instructions: a.instructions + m.instructions, decided: a.decided + m.decided }), { failing: 0, drafted: 0, instructions: 0, decided: 0 });
  const verified = (d: (typeof rows)[number]) => d.verification ? t("{fixed} of {failing} fixed, {broken} broken", { fixed: whole(d.verification.fixed), failing: whole(d.verification.failing), broken: whole(d.verification.broken) }) : d.kind === "instruction" ? t("A person carries it out") : "";
  return (
    <div className="mx-col">
      <Load q={covQ}>
        {cov.length ? (
          <>
            <dl className="mx-tiles">
              <StatTile label={t("Rules with an executable fix")} value={pctOf(total.executable, total.rules)} note={t("{n} of {of} rules", { n: whole(total.executable), of: whole(total.rules) })} bar={share(total.executable)} />
              <StatTile label={t("Their own fix")} value={whole(total.explicit)} note={t("authored on the rule")} bar={share(total.explicit)} />
              <StatTile label={t("Derived as the rule runs")} value={whole(total.implicit)} note={t("value list, domain, check table, pattern")} bar={share(total.implicit)} />
              <StatTile label={t("Derived from the rule's source")} value={whole(total.derived)} note={t("target keys, SAP date; runs once approved")} bar={share(total.derived)} />
            </dl>
            <DataTable
              label={t("Fix coverage by object")}
              height={280}
              rows={cov}
              rowKey={(c) => c.module}
              columns={[
                { key: "m", label: t("Object"), render: (c: (typeof cov)[number]) => mod(c.module), sort: (c) => c.module },
                { key: "r", label: t("Rules"), render: (c) => whole(c.rules), sort: (c) => c.rules },
                { key: "o", label: t("Own fix"), render: (c) => whole(c.explicit ?? 0), sort: (c) => c.explicit ?? 0 },
                { key: "i", label: t("As the rule runs"), render: (c) => whole(c.implicit ?? 0), sort: (c) => c.implicit ?? 0 },
                { key: "d", label: t("From the source"), render: (c) => whole(c.derived ?? 0), sort: (c) => c.derived ?? 0 },
                { key: "e", label: t("Executable"), render: (c) => pctOf(c.executable ?? c.with_fix, c.rules), sort: (c) => (c.rules ? (c.executable ?? c.with_fix) / c.rules : 0) },
                { key: "n", label: t("Most common reason for none"), render: (c) => { const r = topReason(c); return r ? t("{reason} ({n})", { reason: noFixText(r[0]), n: whole(r[1]) }) : ""; } },
              ]}
            />
          </>
        ) : <EmptyState heading={t("No rules loaded")} body={t("Coverage shows once rule packs are loaded.")} />}
      </Load>
      <Card title={t("Draft fixes for every failing rule")} sub={t("Drafts a fix for each failing rule and move check of the latest run per object. Each fix is checked by running the rule again on the fixed records before it is shown. A second person approves it.")}
        action={<Button variant="primary" disabled={!author || start.isPending || run?.status === "queued"} title={!author ? roleReason("manage_rules") : run?.status === "queued" ? t("A drafting run is already under way.") : undefined} onClick={() => start.mutate(undefined)}>{t("Draft fixes")}</Button>}>
        <Load q={bulk}>
          {!run || run.status === "none" ? <p className="mx-muted">{t("No drafting run yet.")}</p>
            : run.status === "queued" ? <p className="mx-muted" role="status">{t("Drafting is under way.")}</p>
            : (
              <p className="mx-muted">
                {run.status === "timed_out" ? t("The last run stopped at its time limit; objects it reached are kept.") : t("Last run finished.")}{" "}
                {t("{failing} failing rules and checks: {drafted} verified drafts, {instructions} instructions, {decided} already decided.", { failing: whole(sums.failing), drafted: whole(sums.drafted), instructions: whole(sums.instructions), decided: whole(sums.decided) })}
              </p>
            )}
        </Load>
      </Card>
      <FixQuality />
      <Load q={q}>
        {rows.length ? (
          <DataTable
            selection="multi"
            selectedKeys={keys}
            onSelectedKeys={setKeys}
            bulkActions={author ? [{ id: "approve", label: t("Approve the chosen drafts"), run: (ks) => { many.mutate(ks.slice(0, 500)); setKeys([]); } }] : []}
            columns={[
              { key: "r", label: t("Rule"), render: (d: (typeof rows)[number]) => <FieldChip code={d.rule_id} description={d.rule_text ?? undefined} />, sort: (d) => d.rule_id },
              { key: "f", label: t("Field"), render: (d) => (d.field ? field(d.field) : "") },
              { key: "m", label: t("Object"), render: (d) => (d.module ? mod(d.module) : "") },
              { key: "k", label: t("How"), render: (d) => (d.kind === "instruction" && d.instruction ? <>{fixKindText(d.kind)}: {d.instruction}</> : fixKindText(d.kind) || (d.source === "llm" ? t("Drafted by the model from the shape") : t("Reshaped by the engine"))) },
              { key: "b", label: t("Values from"), render: (d) => (valuesFrom(d.basis) ? <FieldChip code={valuesFrom(d.basis) ?? ""} /> : "") },
              { key: "v", label: t("Verified"), render: verified },
              { key: "s", label: t("Status"), render: (d) => (d.status === "approved" ? t("Approved") : d.status === "rejected" ? t("Rejected") : d.status === "none" ? noFixText(d.reason) : t("Waiting for a second person")), sort: (d) => d.status },
              { key: "c", label: t("Confidence"), render: (d) => (d.confidence === "high" ? t("High") : d.confidence === "medium" ? t("Medium") : d.confidence === "low" ? t("Low") : "") },
              { key: "a", label: t("Actions"), render: (d) => (
                <span className="mx-rules-row">
                  {d.rule_id.startsWith("move:") ? null : <Button variant="ghost" href={withFixture(`/r/${encodeURIComponent(d.rule_id)}`, fixture)}>{t("Open the rule")}</Button>}
                  <Button variant="secondary" disabled={!author || d.status !== "pending" || ok.isPending} title={ok.isPending ? t("Wait for the last action to finish.") : !author ? roleReason("manage_rules") : d.status === "approved" ? t("Already approved.") : undefined} onClick={() => ok.mutate(d.rule_id)}>{t("Approve")}</Button>
                  <Button variant="ghost" disabled={!author || d.status !== "pending" || no.isPending} title={no.isPending ? t("Wait for the last action to finish.") : !author ? roleReason("manage_rules") : d.status === "rejected" ? t("Already rejected.") : undefined} onClick={() => no.mutate(d.rule_id)}>{t("Reject")}</Button>
                </span>
              ) },
            ]}
            rows={rows}
            rowKey={(d) => d.rule_id}
            label={t("Fix drafts")}
          />
        ) : <EmptyState heading={t("No fix drafts")} body={t("Draft fixes for every failing rule above, or open a rule and draft one from its Fix tab.")} />}
      </Load>
    </div>
  );
}
