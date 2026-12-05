"use client";

/** Design D insights blocks: the briefing sentence from live data with one main action, and the configuration impact read. */
import { getConfigImpact } from "@/lib/api/v2/object";
import { getFindings, getOverview, type AletheiaFinding } from "@/lib/api/v2/insights";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { t } from "@/lib/v2/i18n";
import { statusBadge } from "@/lib/v2/status-vocab";
import { useRuleText } from "@/lib/v2/sys-queries";
import { Badge, Button, Card, DataTable, FieldChip } from "@/ui/kit";
import { Gate, n0, useQ } from "./shared";

/** One sentence: how many failing rules, how many records, and the rule that matters most. Null when nothing fails. */
export function briefing(fs: AletheiaFinding[], text: (id: string) => string): string | null {
  if (fs.length === 0) return null;
  const top = fs.reduce((a, f) => (f.impact > a.impact ? f : a));
  const records = fs.reduce((s, f) => s + f.affected, 0);
  return t("{n} rules fail on {m} records. Start with {rule}.", { n: n0(fs.length), m: n0(records), rule: `${top.check_id} ${text(top.check_id) || top.name}` });
}

export function Briefing() {
  const fx = useFixture();
  const text = useRuleText();
  const found = useQ("brief-found", () => getFindings());
  const s = briefing(found.data?.findings ?? [], text);
  if (!s) return null;
  return (
    <div className="b8-stack" data-testid="insights-briefing">
      <p className="b8-narr">{s}</p>
      <div><Button variant="primary" href={withFixture("/work?seg=proposed", fx)}>{t("Fix the failing records")}</Button></div>
    </div>
  );
}

/** Which features of the target system each failing rule blocks, with the cost of waiting. */
export function ConfigImpact() {
  const text = useRuleText();
  const ov = useQ("overview", getOverview);
  const run = ov.data?.version_id ?? null;
  const q = useQ("config-impact", () => getConfigImpact(run ?? ""), [run], run != null);
  const rows = q.data ?? [];
  return (
    <Card title={t("Target system features")} sub={t("What each failing rule blocks in the system you are moving to")}>
      <Gate q={q} empty={rows.length === 0} emptyHeading={t("No feature impact mapped")} emptyBody={t("Impact shows which features a failing rule blocks.")}>
        <DataTable label={t("Target system features")} rows={rows} rowKey={(r) => `${r.system}/${r.feature}`}
          columns={[
            { key: "f", label: t("Feature"), render: (r) => r.feature, sort: (r) => r.feature },
            { key: "sys", label: t("System"), render: (r) => r.system },
            { key: "s", label: t("Status"), render: (r) => <Badge {...statusBadge(r.status)} />, sort: (r) => r.status },
            { key: "r", label: t("Blocking rules"), render: (r) => <span className="b8-chips">{r.blocking_findings.map((b) => <FieldChip key={b.check_id} code={b.check_id} description={text(b.check_id)} />)}</span> },
            { key: "n", label: t("Records"), render: (r) => (r.total_affected_records == null ? t("n/a") : n0(r.total_affected_records)), sort: (r) => r.total_affected_records ?? 0, align: "end" },
            { key: "c", label: t("Cost of waiting"), render: (r) => r.opportunity_cost_summary },
          ]} />
      </Gate>
    </Card>
  );
}
