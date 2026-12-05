"use client";

/**
 * Design D analytics blocks, shared by the score lens and the work analytics screen. Each reads one named endpoint
 * (/insights/heatmap, /insights/rules, /rule-feedback, /work/analytics/root-causes, /work/analytics/throughput,
 * /work/analytics/burndown) and shows its codes with their text beside them.
 */
import { useState } from "react";
import { getHeatmap, type HeatRow as ScoreRow } from "@/lib/api/v2/score";
import { getRuleRanking } from "@/lib/api/v2/insights";
import { getBurndown, getRootCauses, getRuleFeedback, getThroughput } from "@/lib/api/v2/work-analytics";
import { t } from "@/lib/v2/i18n";
import { labelText } from "@/lib/v2/labels";
import { useRuleText } from "@/lib/v2/sys-queries";
import { fixed, whole } from "@/lib/v2/format";
import { BarList, Card, FieldChip, Heatmap, Tabs, TrendArea } from "@/ui/kit";
import type { HeatRow as KitRow } from "@/ui/kit/Heatmap";
import { Gate, day, modText, pc, sevOf, useQ } from "./shared";

const heatRow = (r: ScoreRow): KitRow => ({ ...r, cap_reason: r.cap_reason ?? undefined,
  tier: Object.fromEntries(Object.entries(r.tier).flatMap(([k, v]) => (v ? [[k, v]] : []))) });

/** Object by dimension as the kit heatmap: band colour plus the printed score, gates at 70 and 85 read from the legend. */
export function DimensionHeat() {
  const heat = useQ("score-heat", getHeatmap);
  const h = heat.data;
  return (
    <Card title={t("Object by dimension")} sub={t("Latest run, each object scored on the six dimensions")}>
      <Gate q={heat} empty={!h || h.rows.length === 0} emptyHeading={t("No dimension scores yet")} emptyBody={t("They appear after the first scored run.")}>
        {h ? (
          <Heatmap ariaLabel={t("Object by dimension")} naLabel={t("n/a")} nameOf={modText} dimName={(d) => labelText(d)}
            dimensions={h.dimensions} rows={h.rows.map(heatRow)} />
        ) : null}
      </Gate>
    </Card>
  );
}

/** Failing records sliced by every dimension the endpoint reports (plant, company code, country when present). */
export function Slices() {
  const roots = useQ("wa-roots", getRootCauses);
  const dims = roots.data?.dimensions ?? [];
  const [pick, setPick] = useState<string | null>(null);
  const cur = dims.find((d) => d.field === pick) ?? dims[0];
  return (
    <Card title={t("Where the records sit")} sub={t("Failing records by slice")}>
      <Gate q={roots} empty={!cur} emptyHeading={t("No cause data yet")} emptyBody={t("Causes appear here after fixes are decided.")}>
        {cur ? (
          <div className="b8-stack">
            <Tabs idBase="wa-slice" label={t("Slice")} value={cur.field} onChange={setPick} items={dims.map((d) => ({ id: d.field, label: d.label }))} />
            <div role="tabpanel" id={`wa-slice-panel-${cur.field}`} aria-labelledby={`wa-slice-tab-${cur.field}`}>
              <BarList label={t("Records by {slice}", { slice: cur.label })}
                items={cur.top.map((x) => ({ id: x.value, label: `${cur.label} ${x.value}`, value: x.records, display: `${whole(x.records)} (${pc(x.share_pct)})`, sev: x.critical ? "critical" : undefined }))} />
              <p className="mx-muted">{t("{n} of {m} records, {v} values", { n: whole(cur.records), m: whole(roots.data?.total_records ?? 0), v: whole(cur.values) })}</p>
            </div>
          </div>
        ) : null}
      </Gate>
    </Card>
  );
}

/** Rule effectiveness: pass rate of the worst rules, and how often people called a flag wrong. */
export function RuleEffect() {
  const text = useRuleText();
  const rank = useQ("wa-rank", () => getRuleRanking(8));
  const fb = useQ("wa-fb", () => getRuleFeedback());
  const rows = rank.data?.rows ?? [];
  const wrong = fb.data?.rules ?? [];
  return (
    <Card title={t("Rule effectiveness")} sub={t("Pass rate of the failing rules, and the flags people marked wrong")}>
      <Gate q={rank} empty={rows.length === 0 && wrong.length === 0} emptyHeading={t("No rule results yet")} emptyBody={t("They appear after the first scored run.")}>
        <div className="b8-stack">
          {rows.length ? (
            <BarList label={t("Pass rate by rule")} max={100}
              items={rows.map((r) => ({ id: r.check_id, label: `${r.check_id} ${text(r.check_id) || r.name}`, value: (r.pass_rate ?? 0) * 100, display: pc(r.pass_rate == null ? null : r.pass_rate * 100), sev: sevOf(r.severity) }))} />
          ) : null}
          {wrong.length ? (
            <BarList label={t("Flags marked wrong")} max={100}
              items={wrong.map((r) => ({ id: r.check_id, label: `${r.check_id} ${text(r.check_id)}`, value: (r.false_positive_rate ?? 0) * 100, display: `${pc(r.false_positive_rate == null ? null : r.false_positive_rate * 100)} (${whole(r.false_positive)} / ${whole(r.flagged)})` }))} />
          ) : null}
          <ul className="b8-chips">{rows.slice(0, 4).map((r) => <li key={r.check_id}><FieldChip code={r.check_id} description={r.name} /></li>)}</ul>
        </div>
      </Gate>
    </Card>
  );
}

/** Decisions per day across the team. */
export function ThroughputTrend() {
  const thr = useQ("wa-thr", getThroughput);
  const days = thr.data?.days ?? [];
  return (
    <Card title={t("Steward throughput")} sub={t("Decisions per day, last {n} days", { n: whole(thr.data?.window_days ?? 0) })}>
      <Gate q={thr} empty={days.length === 0} emptyHeading={t("No decisions yet")} emptyBody={t("A decision appears here once a person accepts, edits or rejects a fix.")}>
        <TrendArea label={t("Decisions per day")} emptyLabel={t("No decisions yet")} points={days.map((d) => ({ axis: day(d.day), title: day(d.day), value: d.total }))} />
      </Gate>
    </Card>
  );
}

/** One caption under the burndown: the pace and the finish it projects. */
export function BurnCaption() {
  const q = useQ("wa-burn-cap", getBurndown);
  const b = q.data;
  if (!b) return null;
  return (
    <p className="mx-muted" data-testid="burn-caption">
      {b.projected_finish
        ? t("At {n} issues a day, the {o} open issues reach zero on {d}.", { n: fixed(b.pace_per_day, 1), o: whole(b.open_now), d: day(b.projected_finish) })
        : t("No projected finish yet: nothing fixed in the last {n} days.", { n: whole(b.pace_window_days) })}
    </p>
  );
}
