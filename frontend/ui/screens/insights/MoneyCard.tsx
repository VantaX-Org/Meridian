"use client";

import { useMoney } from "@/lib/v2/step9-queries";
import { useRuleText } from "@/lib/v2/sys-queries";
import { t } from "@/lib/v2/i18n";
import { BarList, Card, FieldChip, StatTile } from "@/ui/kit";
import { Gate, Tbl, day, money, n0 } from "./shared";

/**
 * What the blocked features cost while they stay blocked (GET /impact/money, landscape scope): the cost per month,
 * the cost so far, and which waves and objects would unblock the most value once clean.
 */
export function MoneyCard() {
  const q = useMoney("landscape", null);
  const ruleText = useRuleText();
  const d = q.data;
  const cur = d?.currency ?? null;
  return (
    <Card title={t("Cost of waiting")} sub={t("What each blocked feature costs per month until its rules pass, from the tenant cost model.")}>
      <Gate q={q} empty={!d || d.features.length === 0} emptyHeading={t("No blocked features")} emptyBody={t("No failing rule blocks a business feature in the latest runs.")}>
        {d ? (
          <div className="mx-col">
            {!d.cost_model ? <p className="mx-muted">{t("No cost model is set, so the money figures show n/a. Set values per record in the cost model to price the delay.")}</p> : null}
            <dl className="mx-tiles">
              <StatTile label={t("Cost per month")} value={money(d.totals.opportunity_cost_per_month, cur)} note={t("Value the blocked features hold back each month")} />
              <StatTile label={t("Cost so far")} value={money(d.totals.cumulative_cost, cur)} note={t("Since each feature was first blocked, as of {date}", { date: day(d.as_of) })} />
              <StatTile label={t("Features blocked")} value={n0(d.totals.features_blocked)} note={t("{n} more degraded", { n: n0(d.totals.features_degraded) })} />
            </dl>
            {d.ranking.waves.length ? <BarList label={t("Value unblocked per month by wave")} items={d.ranking.waves.map((w) => ({ id: w.id, label: w.name, value: w.value_unblocked_per_month ?? 0, display: money(w.value_unblocked_per_month, cur), title: w.features.join(", ") }))} /> : null}
            {d.ranking.objects.length ? <BarList label={t("Value unblocked per month by object")} items={d.ranking.objects.map((o) => ({ id: o.id, label: o.name, value: o.value_unblocked_per_month ?? 0, display: money(o.value_unblocked_per_month, cur), title: o.features.join(", ") }))} /> : null}
            <Tbl id="blocked-features-and-their-cost" label={t("Blocked features and their cost")} rows={d.features} rowKey={(f) => `${f.system_id ?? ""}/${f.feature}`} cols={[
              { key: "f", label: t("Feature"), render: (f) => f.feature },
              { key: "sys", label: t("System"), render: (f) => f.system ?? t("n/a") },
              { key: "s", label: t("Status"), render: (f) => (f.status === "blocked" ? t("Blocked") : t("Degraded")) },
              { key: "rec", label: t("Records"), end: true, render: (f) => n0(f.records) },
              { key: "m", label: t("Months blocked"), end: true, render: (f) => n0(f.months_blocked) },
              { key: "pm", label: t("Cost per month"), end: true, render: (f) => money(f.opportunity_cost_per_month, cur) },
              { key: "cum", label: t("Cost so far"), end: true, render: (f) => money(f.cumulative_cost, cur) },
              { key: "rules", label: t("Blocking rules"), render: (f) => f.blocking_rules.map((r) => <FieldChip key={r} code={r} description={ruleText(r)} />) },
            ]} />
          </div>
        ) : null}
      </Gate>
    </Card>
  );
}
