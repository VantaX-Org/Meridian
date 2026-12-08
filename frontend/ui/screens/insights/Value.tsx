"use client";

import { useCrumbs } from "@/ui/screens/flow";
import { labelText } from "@/lib/v2/labels";

/** "affected_count × 5,000 ZAR" reads "records affected × 5,000 ZAR". */
const methodText = (m: string | null | undefined) => (m ?? "").replace(/\b(?:affected_count|count)\b/g, t("records affected"));
import { getImpactPortfolio, getValue } from "@/lib/api/v2/analytics";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { BarList, Card, PageHeader, StatTile, TrendArea, useAletheiaScope } from "@/ui/kit";
import { Gate, InsightsNav, Tbl, money, n0, n1, useQ } from "./shared";

export function Value() {
  const crumbs = useCrumbs();
  useInterfaceLang();
  const val = useQ("value", getValue);
  const port = useQ("portfolio", getImpactPortfolio);
  const v = val.data;
  useAletheiaScope({
    key: "insights/value",
    label: t("Asking about the value"),
    suggestions: [t("How is the return calculated?"), t("Which finding saved the most?"), t("What is still at risk?")],
    context: v?.version_id ? { version_id: v.version_id } : undefined,
  });
  const cur = v?.roi.currency;
  const rows = port.data?.impacts ?? [];
  return (
    <div className="b8-page">
      <PageHeader crumbs={crumbs("insights",t("Value"))} title={t("Value")} context={t("What the programme returns against what it costs, and how each figure is worked out.")}
        tabs={<InsightsNav here="value" />} />
      <Gate q={val} empty={!v || !v.roi} emptyHeading={t("No value measured yet")} emptyBody={t("Value appears once findings are fixed and costed.")}>
        {v ? (
          <div className="b8-stack">
            <dl className="mx-tiles">
              <StatTile label={t("Risk mitigated")} value={money(v.roi.risk_mitigated, cur)} note={t("Estimated cost of the errors avoided")} />
              <StatTile label={t("Subscription per year")} value={money(v.roi.subscription_annual, cur)} note={t("What the platform costs each year")} />
              <StatTile label={t("Return multiple")} value={`${n1(v.roi.roi_multiple)}x`} note={t("Value returned for each unit spent")} />
              <StatTile label={t("Payback, months")} value={n1(v.roi.payback_months)} note={t("Months until the value covers the cost")} />
            </dl>
            <Card title={t("Return over time")}>
              <TrendArea label={t("Cumulative return multiple")} emptyLabel={t("No history yet")} points={v.cost_avoidance_history.map((h) => ({ axis: h.period, title: h.period, value: h.cumulative_roi_multiple }))} />
            </Card>
            <Card title={t("Risk by category")}>
              <BarList label={t("Annual risk by category")} items={v.impacts.map((i) => ({ id: i.category, label: labelText(i.category), value: i.annual_risk, display: money(i.annual_risk, i.currency) }))} />
            </Card>
            <Card title={t("How each figure is worked out")}>
              <Tbl id="value-calculation" label={t("Value calculation")} rows={v.impacts} rowKey={(r) => r.category} cols={[
                { key: "c", label: t("Category"), render: (r) => labelText(r.category) },
                { key: "r", label: t("Annual risk"), end: true, render: (r) => money(r.annual_risk, r.currency) },
                { key: "m", label: t("Mitigated"), end: true, render: (r) => money(r.mitigated, r.currency) },
                { key: "f", label: t("Findings"), end: true, render: (r) => n0(r.finding_count) },
                { key: "x", label: t("Method"), render: (r) => methodText(r.calculation_method) },
              ]} />
            </Card>
          </div>
        ) : null}
      </Gate>
      <Card title={t("Impact portfolio")}>
        <Gate q={port} empty={rows.length === 0} emptyHeading={t("No impact portfolio yet")}>
          <Tbl id="impact-portfolio" label={t("Impact portfolio")} rows={rows} rowKey={(r) => r.category} cols={[
            { key: "c", label: t("Category"), render: (r) => labelText(r.category) },
            { key: "r", label: t("Annual risk"), end: true, render: (r) => money(r.annual_risk, r.currency) },
            { key: "m", label: t("Mitigated"), end: true, render: (r) => money(r.mitigated, r.currency) },
          ]} />
        </Gate>
      </Card>
    </div>
  );
}
