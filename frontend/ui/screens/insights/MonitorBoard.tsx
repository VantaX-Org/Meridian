"use client";

import { formatDate } from "@/lib/format";
/**
 * The top of the Monitor route: what the learned monitors found on the latest run, the score per run against its
 * usual band, new findings per run and the breaks held back under a raised minimum. Every figure is read from an
 * existing endpoint; what none supplies is left out (see the change report).
 */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";
import { groupByRun, useFeed } from "@/lib/api/next/monitor";
import { getForesight } from "@/lib/api/v2/aletheia-engine";
import { useHref } from "../load/common";
import { acknowledgeBreak, getBreakEvidence, getLearnedMonitors, type BreakMetric, type LearnedBreak } from "@/lib/api/v2/learned-monitors";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { labelText, moduleText } from "@/lib/v2/labels";
import { statusBadge } from "@/lib/v2/status-vocab";
import { describeField } from "@/lib/v2/sap-fields";
import { BarList, Badge, ActionMenu, Button, Card, DataTable, EmptyState, FieldChip, KpiStrip, ScoreRuler, Select, SeverityPill, Skeleton, TrendArea, useToast } from "@/ui/kit";
import { ForecastChart } from "./ForecastChart";
import { FxExport } from "./fusion/FusionShell";
import { compactCount, score } from "../object/format";
import { MdmSeriesCard, QueueCards } from "./MonitorSeries";
import { day, sevLabel, sevOf, useQ } from "./shared";
import "./monitorboard.css";

const SEV = ["critical", "high", "medium", "low"] as const;
const kindText = (k: LearnedBreak["kind"]): string => ({
  field_emptied: t("Field emptied"), fail_rate_jump: t("Fail rate jump"), format_break: t("Format break"), volume_drop: t("Volume drop"),
  volume_spike: t("Volume spike"), pattern_shift: t("Pattern shift"), range_shift: t("Range shift"), score_drop: t("Score drop"), cardinality_shift: t("Cardinality shift"),
})[k];
const unitText = (m: BreakMetric): string => ({
  blank_pct: t("% empty"), fail_rate: t("% failing"), unparse_pct: t("% bad format"), pattern_pct: t("% off pattern"), distinct_pct: t("% distinct"),
  records: t("records"), score: t("points"), num_mean: "", num_max: "", num_min: "", date_max: "", date_min: "",
})[m];
/** Metrics whose figure is a plain number on a scale a band can show; num_* and date_* are read from the explanation. */
const banded = (b: LearnedBreak) => b.expected_low !== null && b.expected_high !== null && !b.metric.startsWith("num_") && !b.metric.startsWith("date_");
const fmt = (b: LearnedBreak, n: number) => (b.metric === "records" ? compactCount(n) : score(n));

function Band({ b }: { b: LearnedBreak }) {
  const lo = b.expected_low ?? 0, hi = b.expected_high ?? 0;
  const min = Math.min(lo, b.observed), max = Math.max(hi, b.observed), span = max - min || 1;
  const at = (n: number) => `${((n - min) / span) * 100}%`;
  return (
    <div className="mb-band" data-sev={b.severity} title={t("Usual range {a} to {b}, this run {c}", { a: fmt(b, lo), b: fmt(b, hi), c: fmt(b, b.observed) })} role="img" aria-label={t("Usual range {a} to {b}, this run {c}", { a: fmt(b, lo), b: fmt(b, hi), c: fmt(b, b.observed) })}>
      <span className="mb-usual" style={{ insetInlineStart: at(lo), inlineSize: `${((hi - lo) / span) * 100}%` }} />
      <span className="mb-dot" style={{ insetInlineStart: at(b.observed) }} />
    </div>
  );
}

/** The time of the last breach with the zone it is shown in, so two readers in two places read the same moment. */
const breachTime = (iso: string): string => formatDate(iso, "datetime");

/** The value of this monitor over the runs the break was judged against (GET /aletheia/monitors/{id}/evidence). */
function RowSpark({ b }: { b: LearnedBreak }) {
  const ev = useQuery({ queryKey: ["next", "monitor", "evidence", b.id], queryFn: () => getBreakEvidence(b.id), staleTime: 60_000 });
  const pts = (ev.data?.runs ?? []).map((r) => ({ axis: r.run_id, title: r.run_at ? day(r.run_at) : t("Run {n}", { n: String(r.run_number ?? "") }), value: r.value }));
  if (pts.length < 2) return null;
  return <TrendArea points={pts} height={32} label={t("Value over the baseline runs")} emptyLabel="" />;
}

export function MonitorBoard({ lead }: { lead?: ReactNode }) {
  useInterfaceLang();
  const href = useHref();
  const router = useRouter();
  const toast = useToast();
  const qc = useQueryClient();
  const mon = useQ("learned", getLearnedMonitors);
  const fore = useQ("aletheia-foresight", getForesight);
  const feed = useFeed({ limit: 200 });
  const [mod, setMod] = useState("");
  const [sev, setSev] = useState("");
  if (mon.isLoading) return <Skeleton lines={5} label={t("Loading the monitor")} />;

  const d = mon.data;
  const mods = Array.from(new Set((d?.coverage ?? []).map((c) => c.module)));
  const all = (d?.breaks ?? []).filter((b) => !mod || b.module === mod);
  const quiet = (d?.below_minimum ?? []).filter((b) => !mod || b.module === mod);
  const open = all.filter((b) => b.status !== "acknowledged");
  const count = (s: string) => open.filter((b) => b.severity === s).length;
  const last = all.map((b) => b.detected_at).sort().pop();
  const ack = (ids: string[]) => Promise.all(ids.map((id) => acknowledgeBreak(id)))
    .then(() => { toast(t("Saved.")); void qc.invalidateQueries({ queryKey: ["b8", "learned"] }); })
    .catch(() => toast(t("That could not be saved."), "bad"));
  const lows = open.filter((b) => b.severity === "low");
  const shown = sev ? all.filter((b) => b.severity === sev) : all;

  const f = fore.data;
  const runs = (f?.runs ?? []).filter((r) => r.composite != null);
  const normal = f?.engine?.normal;
  const chart = runs.map((r) => ({ axis: r.label ?? day(r.run_at), value: r.composite, low: normal?.low ?? null, high: normal?.high ?? null }));
  const latest = runs.length ? (runs[runs.length - 1].composite ?? 0) : null;
  const perRun = groupByRun(feed.data?.items ?? [], feed.data?.runs ?? []).slice(0, 8).reverse();

  return (
    <section className="mb-board" aria-label={t("Monitor at a glance")} data-testid="monitor-board">
      <div className="b8-bar" data-testid="monitor-filters">
        {lead}
        {mods.length > 1 ? (
          <Select aria-label={t("Object")} value={mod} onChange={(e) => setMod(e.target.value)} options={[{ value: "", label: t("All objects") }, ...mods.map((m) => ({ value: m, label: labelText(m) }))]} />
        ) : null}
      </div>
      {!d || (d.coverage.length === 0 && d.breaks.length === 0) ? (
        <EmptyState heading={t("Still learning")} body={t("A monitor needs several runs before it can tell a break from normal.")} />
      ) : (
        <>
          <KpiStrip label={t("Monitors breaking")} cells={[
            { label: t("Monitors breaking"), value: String(open.length), note: last ? t("Checked on every run, last {when}", { when: day(last) }) : t("Checked on every run"), onSelect: () => setSev(""), },
            ...SEV.map((x) => ({ label: sevLabel(x), value: String(count(x)), onSelect: () => setSev(sev === x ? "" : x), selected: sev === x })),
            { label: t("Acknowledged"), value: t("{a} of {b}", { a: all.length - open.length, b: all.length }) },
          ]} />

          <Card title={t("Learned monitors")} sub={t("Usual range learned from the median of earlier runs. Band is usual, dot is this run")}
            action={<span className="mb-actions">
              <Button variant="primary" href={href(mod ? `/work?module=${encodeURIComponent(mod)}` : "/work")}>{t("Clean what broke")}</Button>
              <ActionMenu label={t("More")} items={[
                { id: "ack", label: t("Acknowledge all low"), disabled: lows.length === 0, title: lows.length === 0 ? t("No low alerts are waiting.") : undefined, onClick: () => void ack(lows.map((b) => b.id)) },
                { id: "controls", label: t("Open the controls"), onClick: () => { router.push(href("/monitor/controls")); } },
                { id: "thresholds", label: t("Set alert thresholds in admin"), onClick: () => { router.push(href("/admin/settings")); } },
              ]} />
            </span>}>
            {shown.length === 0 ? <EmptyState heading={t("No breaks")} body={t("Every watched value sits inside its learned range.")} /> : (
              <DataTable<LearnedBreak>
                id="monitor-learned"
                label={t("Learned monitors")}
                rows={shown}
                rowKey={(b) => b.id}
                height={Math.min(480, 44 + shown.length * 44)}
                rowHeight={44}
                columns={[
                  { key: "sev", label: t("Severity"), width: 110, sort: (b) => SEV.indexOf(b.severity as (typeof SEV)[number]), render: (b) => <SeverityPill sev={sevOf(b.severity)} label={sevLabel(b.severity)} /> },
                  { key: "status", label: t("Status"), width: 130, sort: (b) => b.status, render: (b) => <Badge {...statusBadge(b.status)} /> },
                  { key: "kind", label: t("Break"), width: 140, sort: (b) => b.kind, render: (b) => <span className="mb-kind">{kindText(b.kind)}</span> },
                  { key: "subject", label: t("Field"), width: 260, sort: (b) => b.subject_code || b.module, render: (b) => {
                    const code = b.subject_code;
                    const desc = b.subject_description ?? (code.includes(".") ? describeField(code) ?? undefined : undefined);
                    return code && code !== b.module ? <FieldChip code={code} description={desc ?? moduleText(b.module)} /> : <span className="mb-obj">{moduleText(b.module)}</span>;
                  } },
                  { key: "usual", label: t("Usual range"), width: 220, render: (b) => banded(b)
                    ? <span className="mb-cell"><Band b={b} /><span className="mb-note">{t("Usual {a} to {b}", { a: fmt(b, b.expected_low ?? 0), b: fmt(b, b.expected_high ?? 0) })}{b.median !== null ? `, ${t("median {n}", { n: fmt(b, b.median) })}` : ""}</span></span>
                    : <span className="mb-note" title={b.explanation?.sentences?.[0] ?? ""}>{b.explanation?.sentences?.[0] ?? ""}</span> },
                  { key: "observed", label: t("This run"), align: "end", width: 130, sort: (b) => b.observed, render: (b) => banded(b) ? <span className="mb-obs">{fmt(b, b.observed)} {unitText(b.metric)}</span> : null },
                  { key: "trend", label: t("Baseline runs"), width: 140, render: (b) => banded(b) ? <RowSpark b={b} /> : null },
                  { key: "when", label: t("Last breach"), width: 210, sort: (b) => b.detected_at, render: (b) => <span className="mx-num">{breachTime(b.detected_at)}</span> },
                  { key: "act", label: t("Actions"), width: 220, hideable: false, render: (b) => (
                    <span className="mb-actions">
                      {b.status === "acknowledged" ? <span className="mb-note">{b.decided_by ?? t("Acknowledged")}</span> : <Button variant="ghost" onClick={() => void ack([b.id])}>{t("Acknowledge")}</Button>}
                      <Button variant="ghost" href={href(`/work?module=${encodeURIComponent(b.module)}`)}>{t("Open")}</Button>
                    </span>
                  ) },
                ]}
              />
            )}
          </Card>

          <div className="mb-grid">
            <Card title={t("Score after load")} sub={normal?.low != null && normal.high != null ? t("Usual {a} to {b}, gate 85", { a: score(normal.low), b: score(normal.high) }) : t("Gate 85")}>
              {chart.length >= 2 && f ? (
                <div className="mb-stack">
                  <ForecastChart label={t("Score per run against its usual band")} data={chart} target={85} />
                  {latest !== null ? <ScoreRuler ariaLabel={t("Latest score on the ruler, gates at 70 and 85")} marks={[{ id: "now", label: t("Score now"), shown: latest }]} showName={false}
                    labels={{ atRisk: t("At risk"), go: t("Go"), cap70: t("Gate 70, critical cap"), cap85: t("Gate 85, go"), measured: (n) => t("Measured {n}", { n }) }} /> : null}
                </div>
              ) : <EmptyState heading={t("Not enough runs yet")} body={t("Run the object at least twice to see how it changes.")} />}
            </Card>
            <Card title={t("New findings per run")} sub={t("Rule findings that appeared or got worse")}
              action={<FxExport id="new-findings-per-run" title={t("New findings per run")}
                columns={[{ key: "run", header: t("Run") }, { key: "new", header: t("New") }, { key: "regressed", header: t("Regressed") }, { key: "worst", header: t("Worst severity") }]}
                rows={perRun.map((g) => ({ run: g.label || g.version_id, new: g.newCount, regressed: g.regressedCount, worst: SEV.find((s) => g.findings.some((x) => x.severity === s)) ?? null }))} />}>
              {perRun.length === 0 ? <EmptyState heading={t("Nothing new since the last run")} body={t("New findings appear here after the next run.")} /> : (
                <BarList label={t("New findings per run")} items={perRun.map((g) => {
                  const n = g.newCount + g.regressedCount;
                  const worst = SEV.find((s) => g.findings.some((x) => x.severity === s));
                  return { id: g.version_id, label: g.label || g.version_id, value: n, display: String(n), sev: worst ? sevOf(worst) : undefined };
                })} onSelect={(id) => router.push(href(`/run/${encodeURIComponent(id)}`))} />
              )}
            </Card>
          </div>

          <Card title={t("Quiet breaks")} sub={t("Stored, not alerted")}>
            {quiet.length === 0 ? <EmptyState heading={t("No quiet breaks")} body={t("A break that scores well but fails in the target appears here when found.")} /> : (
              <ul className="mb-list" aria-label={t("Quiet breaks")}>
                {quiet.map((b) => (
                  <li key={b.id} className="mb-row">
                    <div className="mb-line">
                      {b.subject_code && b.subject_code !== b.module ? <FieldChip code={b.subject_code} description={b.subject_description ?? describeField(b.subject_code) ?? moduleText(b.module)} /> : <span className="mb-obj">{moduleText(b.module)}</span>}
                      <span className="mb-kind">{kindText(b.kind)}</span>
                    </div>
                    <p className="mb-note">{b.explanation?.sentences?.[0] ?? ""}</p>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </>
      )}
      <QueueCards />
      <MdmSeriesCard />
    </section>
  );
}
