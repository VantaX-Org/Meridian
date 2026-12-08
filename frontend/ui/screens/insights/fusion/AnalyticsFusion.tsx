"use client";

/**
 * Design D analytics: score by run, forecast, score by dimension, where the failures sit, rule effectiveness, steward throughput.
 * Every figure is read from /scores/history, /insights/heatmap, the foresight engine, root causes, rule feedback, throughput and burndown.
 * Gaps: the forecast is for the composite score, not per object; throughput has no accepted-versus-edited split per day.
 */
import { useMemo, useState } from "react";
import { getForesight } from "@/lib/api/v2/aletheia-engine";
import { getRuleRanking } from "@/lib/api/v2/insights";
import { getHeatmap, getScoreHistory } from "@/lib/api/v2/score";
import { getBurndown, getRootCauses, getRuleFeedback, getThroughput, getTimeToFix } from "@/lib/api/v2/work-analytics";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { labelText } from "@/lib/v2/labels";
import { useRuleText } from "@/lib/v2/sys-queries";
import { Button, EmptyState, FieldChip, Select, Skeleton, ScoreLines, heatBand, useAletheiaScope, type ScoreSeries } from "@/ui/kit";
import { useHref } from "../../load/common";
import { ForecastChart } from "../ForecastChart";
import { day, modText, n0, n1, useQ } from "../shared";
import { FusionHead, FusionPage, FxCard, FxExport } from "./FusionShell";

/** One series per object, one value per run on the axis. Runs come from the composite history, oldest first. */
export function objectSeries(h: Awaited<ReturnType<typeof getScoreHistory>>, runs: number, only: string): { axis: string[]; series: ScoreSeries[] } {
  const order = [...h.history].sort((a, b) => a.run_at.localeCompare(b.run_at)).slice(-runs);
  const ids = order.map((r) => r.version_id);
  const series = Object.entries(h.modules)
    .filter(([m]) => !only || m === only)
    .map(([m, rows]) => {
      const by = new Map(rows.map((r) => [r.version_id, r.composite]));
      return { id: m, label: modText(m), values: ids.map((v) => by.get(v) ?? null) };
    })
    .filter((s) => s.values.some((v) => v !== null));
  return { axis: order.map((r) => day(r.run_at)), series };
}

/** Objects whose latest score is above the one before it, out of the objects with two scores. */
export function risers(series: ScoreSeries[]): { up: number; of: number } {
  let up = 0, of = 0;
  for (const s of series) {
    const v = s.values.filter((x): x is number => x !== null);
    if (v.length < 2) continue;
    of += 1;
    if (v[v.length - 1] > v[v.length - 2]) up += 1;
  }
  return { up, of };
}

const scoreTone = (n: number) => (n >= 85 ? "go" : n >= 70 ? "watch" : "stop");

export function AnalyticsFusion() {
  useInterfaceLang();
  const href = useHref();
  const text = useRuleText();
  const [only, setOnly] = useState("");
  const [runs, setRuns] = useState(4);
  const hist = useQ("fx-an-hist", getScoreHistory);
  const heat = useQ("fx-an-heat", getHeatmap);
  const fore = useQ("fx-an-fore", getForesight);
  const roots = useQ("fx-an-roots", getRootCauses);
  const fb = useQ("fx-an-fb", () => getRuleFeedback());
  const rank = useQ("fx-an-rank", () => getRuleRanking(8));
  const thr = useQ("fx-an-thr", getThroughput);
  const burn = useQ("fx-an-burn", getBurndown);
  const ttf = useQ("fx-an-ttf", () => getTimeToFix());

  const { axis, series } = useMemo(() => (hist.data ? objectSeries(hist.data, runs, only) : { axis: [], series: [] }), [hist.data, runs, only]);
  const objects = Object.keys(hist.data?.modules ?? {});
  const rise = risers(series);
  const lowest = [...series].map((s) => ({ s, v: [...s.values].reverse().find((x) => x !== null) ?? null })).filter((x) => x.v !== null).sort((a, b) => (a.v as number) - (b.v as number))[0];
  const title = rise.of === 0
    ? t("Analytics need at least two scored runs.")
    : lowest
      ? t("{up} of {of} objects rose since the previous run. {name} is lowest at {score}.", { up: n0(rise.up), of: n0(rise.of), name: lowest.s.label, score: n0(Math.round(lowest.v as number)) })
      : t("{up} of {of} objects rose since the previous run.", { up: n0(rise.up), of: n0(rise.of) });
  useAletheiaScope({
    key: "insights/analytics", label: t("Scoped to all your objects"), suggestions: [t("Which object is lowest?")],
    answer: () => ({ text: lowest ? t("{name} is lowest at {score}.", { name: lowest.s.label, score: n0(Math.round(lowest.v as number)) }) : t("Analytics need at least two scored runs.") }),
  });

  const f = fore.data;
  const p = f?.projection;
  const fdata = f && p?.available ? [
    ...f.runs.filter((r) => r.composite != null).map((r) => ({ axis: day(r.run_at), value: r.composite })),
    ...(p.band ?? []).map((b) => ({ axis: day(b.date), point: b.point, low: b.low, high: b.high })),
  ] : [];
  const h = heat.data;
  const latest = (m: string) => { const r = hist.data?.modules[m]; return r && r.length ? r[r.length - 1].composite : null; };
  const dims = roots.data?.dimensions ?? [];
  const fbBy = new Map((fb.data?.rules ?? []).map((r) => [r.check_id, r]));
  const rules = (rank.data?.rows ?? []).filter((r) => fbBy.has(r.check_id)).slice(0, 6);
  const days = (thr.data?.days ?? []).slice(-10);
  const maxDay = Math.max(1, ...days.map((d) => d.total));
  const teamOpen = (thr.data?.workload ?? []).reduce((s, w) => s + w.open, 0);

  return (
    <FusionPage>
      <FusionHead eyebrow={t("Analytics, scores, slices, rules and people")} title={title} />
      <div className="fx-pills">
        <Select aria-label={t("Object")} title={t("Show one object or all objects")} value={only} onChange={(e) => setOnly(e.target.value)} options={[{ value: "", label: t("All objects") }, ...objects.map((m) => ({ value: m, label: modText(m) }))]} />
        <Select aria-label={t("Runs shown")} title={t("How many runs the chart shows")} value={String(runs)} onChange={(e) => setRuns(Number(e.target.value))} options={[4, 8, 12].map((n) => ({ value: String(n), label: t("Last {n} runs", { n: String(n) }) }))} />
        <Button href={href("/reports")} title={t("Open the report library to build and download this page")}>{t("Export this page")}</Button>
      </div>

      <div className="fx-row" data-cols="2">
        <FxCard title={t("Score by run")} sub={t("Each object against the 70 and 85 gates")}>
          {hist.isLoading ? <Skeleton lines={6} label={t("Loading {screen}", { screen: t("Analytics") })} /> : series.length === 0 || axis.length < 2 ? <EmptyState heading={t("No score history yet")} body={t("Scores appear here after two scored runs.")} /> : <ScoreLines axis={axis} series={series} ariaLabel={t("Score by run for each object")} label={{ go: t("Go"), gate: t("Gate") }} />}
        </FxCard>
        <FxCard title={t("Forecast")} sub={t("Where the composite score is heading, with a 95% band")}>
          {fdata.length === 0 || !f ? <EmptyState heading={t("No projection yet")} body={t("The forecast needs more scored runs.")} /> : (
            <>
              <ForecastChart label={t("Composite score per run, then the projection with its 95% band")} data={fdata} target={f.target} />
              <p className="fx-note">{t("Rests on: {n} scored runs, {s} points per 30 days.", { n: n0(f.runs.length), s: n1(p?.slope_per_30d) })}</p>
            </>
          )}
        </FxCard>
      </div>

      <div className="fx-row" data-cols="2v">
        <FxCard title={t("Score by quality dimension")} sub={t("Latest run, each object on the six dimensions")} action={h ? <FxExport id="score-by-dimension" title={t("Score by quality dimension")}
          columns={[{ key: "object", header: t("Object") }, ...h.dimensions.map((d) => ({ key: d, header: labelText(d) })), { key: "score", header: t("Score") }]}
          rows={h.rows.map((r) => ({ object: modText(r.module), ...Object.fromEntries(h.dimensions.map((d) => [d, r.scores[d] == null ? null : Math.round(r.scores[d] as number)])), score: latest(r.module) == null ? null : Math.round(latest(r.module) as number) }))} /> : undefined}>
          {!h || h.rows.length === 0 ? <EmptyState heading={t("No dimension scores yet")} body={t("They appear after the first scored run.")} /> : (
            <table className="mx-heat fx-heat" aria-label={t("Score by quality dimension")}>
              <thead><tr><th scope="col">{t("Object")}</th>{h.dimensions.map((d) => <th key={d} scope="col">{labelText(d)}</th>)}<th scope="col">{t("Score")}</th></tr></thead>
              <tbody>
                {h.rows.map((r) => {
                  const s = latest(r.module);
                  return (
                    <tr key={r.module}>
                      <th scope="row">{modText(r.module)}</th>
                      {h.dimensions.map((d) => { const v = r.scores[d]; return v == null ? <td key={d} className="mx-heat-c mx-num" data-band="none">{t("n/a")}</td> : <td key={d} className="mx-heat-c mx-num" data-band={heatBand(v)}>{Math.round(v)}</td>; })}
                      <td className="mx-num fx-score" data-tone={s == null ? undefined : scoreTone(s)}>{s == null ? t("n/a") : Math.round(s)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </FxCard>
        <FxCard title={t("Where the failures sit")} sub={t("Failing records by slice")} action={<FxExport id="failure-slices" title={t("Where the failures sit")}
          columns={[{ key: "slice", header: t("Field") }, { key: "value", header: t("Value") }, { key: "records", header: t("Records") }, { key: "share", header: t("Share") }]}
          rows={dims.flatMap((d) => d.top.map((x) => ({ slice: d.label, value: x.value, records: x.records, share: `${Math.round(x.share_pct)}%` })))} />}>
          {dims.length === 0 ? <EmptyState heading={t("No cause data yet")} body={t("Causes appear here after fixes are decided.")} /> : dims.slice(0, 3).map((d) => (
            <div key={d.field}>
              <p className="fx-group">{d.label}</p>
              <ul className="fx-bars">
                {d.top.slice(0, 4).map((x) => (
                  <li key={x.value}><span>{x.value}</span><span className="fx-track"><i className="fx-fill" style={{ width: `${Math.min(100, Math.round(x.share_pct))}%` }} /></span><span className="fx-val">{n0(x.records)}</span></li>
                ))}
              </ul>
            </div>
          ))}
        </FxCard>
      </div>

      <div className="fx-row" data-cols="2">
        <FxCard title={t("Rule effectiveness")} sub={t("How often a flag was a real problem")} action={<FxExport id="rule-effectiveness" title={t("Rule effectiveness")}
          columns={[{ key: "rule", header: t("Rule") }, { key: "flagged", header: t("Flagged") }, { key: "real", header: t("Real problems") }, { key: "fp", header: t("Marked not an issue") }]}
          rows={rules.map((r) => { const x = fbBy.get(r.check_id)!; return { rule: `${r.check_id} ${text(r.check_id) || r.name}`, flagged: x.flagged, real: x.flagged > 0 ? `${Math.round((x.real / x.flagged) * 100)}%` : t("n/a"), fp: x.false_positive_rate == null ? t("n/a") : `${Math.round(x.false_positive_rate * 100)}%` }; })} />}>
          {rules.length === 0 ? <EmptyState heading={t("No rule feedback yet")} body={t("It appears after people mark flags as real or not an issue.")} /> : (
            <table className="fx-tbl">
              <thead><tr><th scope="col">{t("Rule")}</th><th scope="col" className="fx-end">{t("Flagged")}</th><th scope="col">{t("Real problems")}</th><th scope="col" className="fx-end">{t("Marked not an issue")}</th><th scope="col"><span className="fx-sr">{t("Next step")}</span></th></tr></thead>
              <tbody>
                {rules.map((r) => {
                  const x = fbBy.get(r.check_id)!;
                  const real = x.flagged > 0 ? Math.round((x.real / x.flagged) * 100) : null;
                  const fp = x.false_positive_rate == null ? null : Math.round(x.false_positive_rate * 100);
                  const tune = fp != null && fp >= 20;
                  return (
                    <tr key={r.check_id}>
                      <td><FieldChip code={r.check_id} description={text(r.check_id) || r.name} /></td>
                      <td className="fx-end">{n0(x.flagged)}</td>
                      <td><ul className="fx-bars"><li><span className="fx-track"><i className="fx-fill" style={{ width: `${real ?? 0}%` }} /></span><span className="fx-val">{real == null ? t("n/a") : `${real}%`}</span></li></ul></td>
                      <td className="fx-end">{fp == null ? t("n/a") : `${fp}%`}</td>
                      <td><Button variant="ghost" href={href(`/r/${encodeURIComponent(r.check_id)}${tune ? "?tab=fix" : ""}`/* i18n-ignore */)} title={tune ? t("Open the rule and review its tuned version") : t("Open the rule and its evidence")}>{tune ? t("Tune rule") : t("Open rule")}</Button></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </FxCard>
        <FxCard title={t("Steward throughput")} sub={t("Decisions per day")} action={<FxExport id="steward-throughput" title={t("Steward throughput")}
          columns={[{ key: "day", header: t("Day") }, { key: "total", header: t("Decisions") }]}
          rows={days.map((d) => ({ day: day(d.day), total: d.total }))} />}>
          {days.length === 0 ? <EmptyState heading={t("No decisions yet")} body={t("A decision appears here once a person accepts, edits or rejects a fix.")} /> : (
            <>
              <div className="fx-wk" role="img" aria-label={t("Decisions per day")}>
                {days.map((d) => <div key={d.day} title={`${day(d.day)}: ${n0(d.total)}`}>{n0(d.total)}<i style={{ height: `${Math.max(4, Math.round((d.total / maxDay) * 80))}%` }} /></div>)}
              </div>
              <div className="fx-wkx"><span>{day(days[0].day)}</span><span>{day(days[days.length - 1].day)}</span></div>
            </>
          )}
          <p className="fx-foot">
            {t("{open} open items", { open: n0(burn.data?.open_now ?? 0) })}
            {ttf.data?.overall?.median_days != null ? `, ${t("{n} days median time to fix", { n: n1(ttf.data.overall.median_days) })}` : ""}
            {`, ${t("{n} in the team queue", { n: n0(teamOpen) })}`}
          </p>
        </FxCard>
      </div>
    </FusionPage>
  );
}
