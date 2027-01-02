"use client";

import { RulePrecisionCard } from "./RulePrecisionCard";
import "./rules.css";
import { labelText } from "@/lib/v2/labels";
import { t } from "@/lib/v2/i18n";
import { describeField } from "@/lib/v2/sap-fields";
import { BarList, Button, Card, DataTable, EmptyState, ErrorState, FieldChip, Skeleton, StatTile, YamlView } from "@/ui/kit";
import type { RuleScope } from "@/lib/api/v2/object";
import { useRuleFailuresBy, useRuleHistory } from "@/lib/v2/object-queries";
import { compactCount, pct, sevLabel } from "./format";
import { useRuleReads } from "./queries";
import { formatDate } from "@/lib/format";
import { exportRuleHistory } from "@/lib/api/v2/setup-d";
import { RuleLayersCard, RuleTestsCard } from "./RuleW5Cards";
import { RuleSourceLine } from "./RuleSourceLine";

const fieldCode = (f: string | null | undefined) => (f ? <FieldChip code={f} description={describeField(f) ?? ""} /> : <span className="mx-muted">{t("n/a")}</span>);

export function OverviewTab({ id, scope }: { id: string; scope: RuleScope }) {
  const d = scope.definition;
  const a = scope.authority;
  return (
    <div className="mx-rules-form">
      <dl className="mx-tiles">
        <StatTile label={t("Severity")} value={sevLabel(d.severity)} note={t("How serious a failure of this rule is")} />
        <StatTile label={t("Records failing")} value={compactCount(scope.failing_records)} note={t("Records that fail this rule")} />
        <StatTile label={t("Objects")} value={scope.objects.length} note={t("Objects this rule checks")} />
        <StatTile label={t("Systems")} value={scope.systems.length} note={t("Systems this rule runs on")} />
        <StatTile label={t("Field")} value={fieldCode(d.field)} note={t("Field this rule checks")} />
      </dl>
      <p>{d.message}</p>
      {a.rule_authority ? <p className="mx-muted">{t("Authority: {a}", { a: labelText(a.rule_authority) })}</p> : null}
      <YamlView label={t("Rule definition")} text={d.expression || JSON.stringify(d.params, null, 2)} />
      {scope.objects.length ? (
        <BarList label={t("Where the rule fails")} items={scope.objects.map((o) => ({ id: `${o.system_id}/${o.module}`, label: `${o.label}${o.system_name ? `, ${o.system_name}` : ""}`, value: o.failing, display: compactCount(o.failing) }))} />
      ) : <EmptyState heading={t("This rule fails nowhere")} body={t("Every record passes this rule in this run.")} />}
      {scope.contracts.length ? <p className="mx-muted">{t("Named in {n} data contracts", { n: scope.contracts.length })}</p> : null}
      <Button variant="ghost" href="/admin/scoring">{t("Scoring weights and thresholds")}</Button>
      <RuleLayersCard id={id} />
      <RuleTestsCard id={id} />
      <span hidden>{id}</span>
    </div>
  );
}

export function WhyTab({ id, scope }: { id: string; scope: RuleScope }) {
  const reads = useRuleReads(id);
  const by = useRuleFailuresBy(id);
  const a = scope.authority;
  return (
    <div className="mx-rules-form">
      {a.why_it_matters ? <p>{a.why_it_matters}</p> : null}
      {a.sap_impact ? <p className="mx-muted">{a.sap_impact}</p> : null}
      <RuleSourceLine source={a.source} />
      <RulePrecisionCard checkId={id} />
      <h3 className="mx-card-t">{t("What the rule reads")}</h3>
      {reads.isLoading ? <Skeleton lines={3} label={t("Loading the lineage")} /> : reads.data ? (
        <>
          <div className="mx-rules-row">{reads.data.fields.map((f) => <FieldChip key={f} code={f} description={describeField(f) ?? ""} />)}</div>
          <p className="mx-muted">{t("Tables: {tables}", { tables: reads.data.tables.join(", ") || t("n/a") })}</p>
          {reads.data.glossary_terms.map((g) => <p key={g.id}>{g.business_name}</p>)}
          {reads.data.owners.map((o) => <p key={`${o.kind}${o.ref}`} className="mx-muted">{[o.ref, o.owner_name, o.steward_name].filter(Boolean).join(", ")}</p>)}
        </>
      ) : <p className="mx-muted">{t("Lineage is not available for this rule.")}</p>}
      <h3 className="mx-card-t">{t("Where the failures sit")}</h3>
      {by.data?.groups.length ? by.data.groups.map((g) => (
        <BarList key={g.field} label={g.field} items={g.values.slice(0, 6).map((v) => ({ id: v.value, label: `${g.field} ${v.value}`, value: v.records, display: compactCount(v.records) }))} />
      )) : <EmptyState heading={t("No split of the failures is available.")} body={t("Run the object again to split the failures.")} />}
    </div>
  );
}

export function HistoryTab({ id }: { id: string }) {
  const q = useRuleHistory(id);
  if (q.isLoading) return <Skeleton lines={4} label={t("Loading the history")} />;
  if (q.isError) return <ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const runs = q.data ?? [];
  if (!runs.length) return <EmptyState heading={t("This rule has not run yet")} body={t("Run an object that uses this rule to see its results.")} />;
  // The run before it (older, next in the list) used another revision: the rule changed at this run.
  const changed = new Set(runs.filter((r, i) => r.rule_revision != null && runs[i + 1]?.rule_revision != null && runs[i + 1].rule_revision !== r.rule_revision).map((r) => r.version_id));
  return (
    <Card title={t("Runs")} action={
      <div className="mx-rules-row">
        <Button variant="ghost" title={t("Download the hit rate of this rule per run as CSV")} onClick={() => void exportRuleHistory(id, "csv")}>{t("CSV")}</Button>
        <Button variant="ghost" title={t("Download the hit rate of this rule per run as an Excel workbook")} onClick={() => void exportRuleHistory(id, "xlsx")}>{t("Excel workbook")}</Button>
      </div>
    }>
      <DataTable
        label={t("Rule runs")}
        rowKey={(r) => r.version_id}
        rows={runs}
        height={320}
        columns={[
          { key: "rev", label: t("Revision"), align: "end", render: (r) => (r.rule_revision == null ? "" : <code className="mx-code">{r.rule_revision}</code>) },
          { key: "run_at", label: t("Run"), render: (r) => <span className="mx-col">{formatDate(r.run_at, "datetime")}{changed.has(r.version_id) ? <span className="mx-muted">{t("Rule changed")}</span> : null}</span> },
          { key: "affected_count", label: t("Records failing"), align: "end", render: (r) => compactCount(r.affected_count) },
          { key: "total_count", label: t("Checked"), align: "end", render: (r) => compactCount(r.total_count) },
          { key: "pass_rate", label: t("Pass rate"), align: "end", render: (r) => pct(r.pass_rate) },
          { key: "suppressed", label: t("Suppressed"), render: (r) => (r.suppressed ? t("Yes") : t("No")) },
        ]}
      />
    </Card>
  );
}
