"use client";

/** Findings drawer depth (p18): the failing records of one rule at a run, where the rule applies, the config it depends on and the report's context. */
import { Fragment, useState } from "react";
import type { FindingRow } from "@/lib/api/v2/findings";
import type { FindingRecord } from "@/lib/api/v2/run-ops";
import { exportFailingRecords, getFindingConfigContext, getReportContext, getRuleApplicabilityV2 } from "@/lib/api/v2/finding-drawer";
import type { Applicability } from "@/lib/api/config-load";
import { whole } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { useFindingRecords } from "@/lib/v2/runs-queries";
import { describeField } from "@/lib/v2/sap-fields";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { Button, Card, DataTable, EmptyState, ErrorState, ExportMenu, FieldChip, Skeleton } from "@/ui/kit";
import { Gate, useQ } from "../people/common";
import { WhereFrom } from "./WhereFrom";
import { IntelFindingCard } from "./findingIntel";
import { sevLabel, sevOf } from "./shared";

const applies = (a: Applicability): string =>
  ({ applies: t("Applies"), does_not_apply: t("Does not apply"), applies_by_default: t("Applies by default"), not_available: t("Not available") })[a] ?? a;

/** Every section of the drawer for the selected finding. */
export function FindingDepth({ f }: { f: FindingRow }) {
  const fx = useFixture();
  return (
    <>
      <p className="mx-muted">
        {f.snapshot_id
          ? <>{t("Rule revision {n} on stored data {digest}", { n: f.rule_revision ?? t("n/a"), digest: f.snapshot_id.slice(0, 12) })}{" "}<Button variant="ghost" href={withFixture(`/run/${encodeURIComponent(f.version_id)}`, fx)} title={t("Open the stored data of this run")}>{t("Stored data")}</Button></>
          : <>{f.rule_revision != null ? t("Rule revision {n}", { n: f.rule_revision }) : null}{f.rule_revision != null ? ". " : ""}{t("Stored data not sealed")}</>}
      </p>
      <IntelFindingCard versionId={f.version_id || null} checkId={f.check_id} id={f.check_id} sev={sevOf(f.severity)} sevLabel={sevLabel(f.severity)}
        title={f.business_name || f.remediation_text || f.check_id}
        reach={t("{a} of {b} records fail this rule", { a: whole(f.affected_count), b: whole(f.total_count ?? 0) })} />
      <FailingRecords f={f} />
      <RuleApplies f={f} />
      <ConfigContext f={f} />
      <ReportContext f={f} />
      <WhereFrom versionId={f.version_id || null} checkId={f.check_id} />
    </>
  );
}

/** GET /versions/{id}/findings/{check_id}/records, paged, with the full set as CSV or Excel. */
export function FailingRecords({ f }: { f: FindingRow }) {
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(25);
  const q = useFindingRecords(f.version_id || null, f.check_id, { limit: size, offset: (page - 1) * size });
  const fields = Object.keys(q.data?.records[0]?.field_values ?? {});
  return (
    <Card title={t("Failing records")} sub={t("The records that fail {rule} at this run. Values come from the run, never guessed.", { rule: f.check_id })}>
      {!f.version_id ? <EmptyState heading={t("No run")} body={t("This finding names no run, so there are no records to list.")} />
        : q.isPending ? <Skeleton lines={6} label={t("Loading the failing records")} />
        : q.isError || !q.data ? <ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : (
          <DataTable<FindingRecord> label={t("Failing records")} rows={q.data.records} rowKey={(r) => r.record_key} height={300}
            paging={{ page, pageSize: size, total: q.data.total, onPage: setPage, onPageSize: (n) => { setSize(n); setPage(1); } }}
            toolbar={<ExportMenu formats={[{ id: "xlsx", label: t("Excel") }, { id: "csv", label: t("CSV") }]} count={q.data.total} tip={t("Download every failing record of this rule")}
              onExport={(fmt) => exportFailingRecords(f.version_id, f.check_id, fmt as "csv" | "xlsx")} />}
            columns={[
              { key: "key", label: t("Record"), render: (r) => r.record_key },
              ...fields.map((fd) => ({
                key: fd,
                label: describeField(`${q.data.records[0]?.grain ?? ""}.${fd}`) ?? fd,
                render: (r: FindingRecord) => {
                  const v = r.field_values?.[fd];
                  const s = v === null || v === undefined || v === "" ? t("Blank") : String(v);
                  const label = r.value_labels?.[fd];
                  return label ? <FieldChip code={s} description={label} /> : s;
                },
              })),
            ]} />
        )}
    </Card>
  );
}

/** GET /findings/rules/{check_id}/applicability: one row per active system. */
export function RuleApplies({ f }: { f: FindingRow }) {
  const q = useQ(["rule-applicability", f.check_id, f.module], () => getRuleApplicabilityV2(f.check_id, f.module));
  return (
    <Card title={t("Where this rule applies")} sub={t("Judged from each system's latest loaded configuration.")}>
      <Gate q={q} label={t("Loading where the rule applies")}>
        {(d) => d.systems.length === 0 ? <EmptyState heading={t("No systems")} body={t("No active system to judge this rule against.")} /> : (
          <DataTable<(typeof d.systems)[number]> label={t("Where this rule applies")} rows={d.systems} rowKey={(s) => s.system_id} height={200}
            columns={[
              { key: "sys", label: t("System"), render: (s) => <FieldChip code={s.system_type} description={s.name ?? s.system_id} /> },
              { key: "app", label: t("Applicability"), render: (s) => applies(s.applicability) },
              { key: "why", label: t("Reason"), render: (s) => s.reason ?? "" },
              { key: "where", label: t("Maintained in"), render: (s) => s.configured_in.length === 0 ? t("Not known") : s.configured_in.map((c) => <FieldChip key={c.path} code={c.tcode ?? c.object ?? c.kind} description={c.path} />) },
            ]} />
        )}
      </Gate>
    </Card>
  );
}

/** GET /config-pairing/finding-context: source and target keys of the config object, and the source keys the target lacks. */
export function ConfigContext({ f }: { f: FindingRow }) {
  const q = useQ(["finding-config-context", f.check_id, f.module, f.version_id], () => getFindingConfigContext({ ruleId: f.check_id, module: f.module, versionId: f.version_id || undefined }));
  return (
    <Card title={t("Configuration behind this rule")} sub={t("Source keys of the config object this rule checks against, and those missing in the target.")}>
      <Gate q={q} label={t("Loading the configuration")}>
        {(d) => !d || !d.object ? <EmptyState heading={t("No config object")} body={t("This rule does not depend on a configuration object.")} /> : (
          <dl className="mx-kv">
            <dt>{t("Object")}</dt><dd><FieldChip code={d.object} description={describeField(d.object) ?? undefined} /></dd>
            <dt>{t("Target")}</dt><dd>{d.baseline ? t("{label} (baseline)", { label: d.target_label }) : d.target_label}</dd>
            <dt>{t("Source keys")}</dt><dd>{d.source.length ? d.source.join(", ") : t("None loaded")}</dd>
            <dt>{t("Target keys")}</dt><dd>{d.target.length ? d.target.join(", ") : t("None loaded")}</dd>
            <dt>{t("Missing in target")}</dt><dd>{d.missing_total === 0 ? t("None") : `${d.missing.join(", ")} (${whole(d.missing_total)})`}</dd>
          </dl>
        )}
      </Gate>
    </Card>
  );
}

/** GET /findings/{finding_id}/report-context: patterns, effort, fix order and flags from the run's report. */
export function ReportContext({ f }: { f: FindingRow }) {
  const q = useQ(["finding-report-context", f.id], () => getReportContext(f.id));
  return (
    <Card title={t("Report context")} sub={t("What the run's report says about this rule.")}>
      <Gate q={q} label={t("Loading the report context")}>
        {(d) => {
          const c = d.report_context;
          if (!c) return <EmptyState heading={t("No report yet")} body={t("The run has no report, so there is no context for this rule.")} />;
          return (
            <dl className="mx-kv">
              {c.executive_summary ? <><dt>{t("Summary")}</dt><dd>{c.executive_summary}</dd></> : null}
              {c.effort_estimate ? <><dt>{t("Effort")}</dt><dd>{t("{h} person-hours, {c} complexity ({basis})", { h: c.effort_estimate.estimated_person_hours, c: c.effort_estimate.fix_complexity, basis: c.effort_estimate.estimation_basis })}</dd></> : null}
              {c.fix_sequence ? <><dt>{t("Fix order")}</dt><dd>{t("Step {n}: {why}", { n: c.fix_sequence.sequence, why: c.fix_sequence.reason })}</dd></> : null}
              {c.flags.length ? <><dt>{t("Flags")}</dt><dd>{c.flags.map((x) => x.flag).join(", ")}</dd></> : null}
              {c.cross_finding_patterns.map((p) => (
                <Fragment key={p.pattern_description}>
                  <dt>{t("Shared pattern")}</dt>
                  <dd>{t("{text} {n} shared records across {rules}. {how}", { text: p.pattern_description, n: whole(p.shared_record_count), rules: p.affected_check_ids.join(", "), how: p.recommended_approach })}</dd>
                </Fragment>
              ))}
            </dl>
          );
        }}
      </Gate>
    </Card>
  );
}
