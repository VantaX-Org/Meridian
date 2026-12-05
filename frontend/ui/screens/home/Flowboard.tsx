"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { getAttention } from "@/lib/api/v2/attention";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { usePortfolio } from "@/lib/api/next/portfolio";
import { useLandscape } from "@/lib/v2/queries";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { int } from "@/lib/v2/score";
import { Button, Card, CycleBoard, EmptyState, ReadinessMap, ErrorState, KpiStrip, MasterList, PageHeader, ScoreRuler, Skeleton, useAletheiaScope, type CycleStep, type RulerMark, type Severity } from "@/ui/kit";
import { BOARD_COLS, boardCol, boardStatus, type BoardCol, type BoardStatus } from "./board";
import { objectPath } from "./links";

const colName = (c: BoardCol): string => ({ pull: t("Pull"), export: t("Export to Excel"), fix: t("Fix"), import: t("Import"), rescore: t("Re-score"), load: t("Load") })[c];
const colAction = (c: BoardCol): string => ({ pull: t("Pull data"), export: t("Export workbook"), fix: t("Open fixes"), import: t("Import workbook"), rescore: t("Re-score"), load: t("Load to target") })[c];
const emptyReason = (c: BoardCol): string => ({ pull: t("No object is waiting for a pull."), export: t("No object is waiting for export."), fix: t("No object is being fixed in Excel."), import: t("No object is waiting for import."), rescore: t("No object is waiting for a new score."), load: t("No object is ready to load.") })[c];
const emptyAction = (c: BoardCol): string => ({ pull: t("Pull an object"), export: t("Open objects"), fix: t("Open objects"), import: t("Import a workbook"), rescore: t("Open objects"), load: t("See what is held") })[c];
const emptyHref = (c: BoardCol): string => (c === "load" ? "/o?zone=held" : "/o");
const toneOf = (n: number | null): "go" | "watch" | "stop" => (n === null ? "stop" : n >= 85 ? "go" : n >= 70 ? "watch" : "stop");
const sevLabel = (s: string): string => (s === "critical" ? t("Critical") : s === "high" ? t("High") : s === "medium" ? t("Medium") : s === "low" ? t("Low") : s === "good" ? t("Good") : t("Info"));

/** Flowboard home: one column per clean-cycle step, one card per object in the column of its current step. */
export function Flowboard() {
  useInterfaceLang();
  const fx = useFixture();
  const router = useRouter();
  const land = useLandscape(null);
  const pf = usePortfolio({}, true);
  const att = useQuery({ queryKey: ["next", "home-attention", fx], queryFn: () => getAttention({}), staleTime: 30_000 });
  const href = (p: string) => withFixture(p, fx);
  const rows = pf.data?.objects ?? [];

  useAletheiaScope({
    key: "home",
    label: t("Asking about all objects"),
    suggestions: [t("What needs me first?"), t("Which objects are closest to ready?")],
    answer: (p) => ({ text: p === t("Which objects are closest to ready?")
      ? rows.filter((r) => r.composite_score !== null).sort((a, b) => (b.composite_score ?? 0) - (a.composite_score ?? 0)).slice(0, 3).map((r) => `${r.label}: ${Math.round(r.composite_score ?? 0)}`).join("; ") || t("No scored object yet.")
      : att.data?.items[0] ? `${att.data.items[0].title}. ${att.data.items[0].detail}` : t("Nothing needs you right now.") }),
  });

  // The board paints from the portfolio alone; the landscape fills the KPI strip when it arrives.
  if (pf.isLoading) return <Skeleton lines={8} label={t("Loading the home screen")} />;
  if (pf.isError) return <ErrorState heading={t("The overview could not be loaded")} retryLabel={t("Try again")} onRetry={() => void pf.refetch()} />;

  const systems = land.data?.systems ?? [];
  const cells = land.data?.cells ?? [];
  const strip = land.data?.status_strip;
  const count = (s: BoardStatus) => rows.filter((r) => boardStatus(r) === s).length;
  const scored = rows.length - count("none");
  const sysName = new Map(systems.map((x) => [x.id, x.name]));
  const marks: RulerMark[] = rows.filter((r) => r.composite_score !== null).sort((a, b) => (a.composite_score ?? 0) - (b.composite_score ?? 0)).map((r) => ({
    id: r.module + r.system_id,
    label: r.system_id && sysName.get(r.system_id) ? t("{object} in {system}", { object: r.label, system: sysName.get(r.system_id) as string }) : r.label,
    shown: r.composite_score ?? 0, measured: r.capped ? r.measured_score : null, tone: toneOf(r.composite_score),
    caption: r.capped && r.composite_score != null ? (r.composite_score <= 70 ? t("Held at the 70 gate by 2 or more critical rules") : t("Held at the 85 gate by 1 critical rule")) : undefined,
    href: href(objectPath(r, systems)),
  }));
  const labels = { atRisk: t("At risk"), go: t("Go"), cap70: t("Cap at 70"), cap85: t("Cap at 85"), measured: (n: number) => t("Measured {n}", { n }) };
  const items = att.data?.items ?? [];
  const attRows = items.slice(0, 8).map((i) => ({
    id: i.id,
    severity: (["critical", "high", "medium", "low"].includes(i.severity) ? i.severity : "low") as Severity,
    severityLabel: sevLabel(i.severity),
    text: `${i.title}. ${i.detail}`,
    countLabel: i.action_label,
  }));

  return (
    <div className="mx-home">
      <PageHeader
        title={t("Where every object is in the clean cycle")}
        crumbs={[{ label: t("Home") }]}
        lead={scored ? t("{r} of {n} objects are ready to load. {h} are held under 85.", { r: count("ready"), n: rows.length, h: count("held") }) : t("No object has a score yet. Pull one to start.")}
        meta={[t("Each column is a step. Move an object right until it loads."), strip?.records_checked != null && strip.rules_measured != null ? t("Latest run checked {n} records against {r} rules.", { n: int(strip.records_checked), r: int(strip.rules_measured) }) : null]}
      />
      <KpiStrip label={t("Portfolio at a glance")} cells={[
        { label: t("Critical rules over limit"), value: land.data?.sentence ? int(land.data.sentence.critical_over_tolerance) : null, href: href("/work/findings?severity=critical") },
        { label: t("Open work"), value: cells.length ? int(cells.reduce((n, c) => n + (c.open_work ?? 0), 0)) : null, href: href("/work") },
        { label: t("Objects"), value: int(rows.length), href: href("/o") },
        { label: t("Ready"), value: scored ? int(count("ready")) : null, note: t("Score 85 or more"), href: href("/o?zone=go") },
        { label: t("Held under 85"), value: scored ? int(count("held")) : null, note: t("Score under 85"), href: href("/o?zone=held") },
        { label: t("Not scored yet"), value: int(count("none")), note: t("Pull to score"), href: href("/o?zone=none") },
      ]} />
      {rows.length ? (
        <CycleBoard
          label={t("Objects by clean cycle step")}
          names={BOARD_COLS.map(colName) as [string, string, string, string, string, string]}
          objects={rows.map((r) => ({ module: r.module, label: r.label, composite_score: r.composite_score, previous_score: r.previous_score, step: (BOARD_COLS.indexOf(boardCol(r)) + 1) as CycleStep, run_number: r.run_number ?? 0, trend: r.trend }))}
          columnLabel={(_s, name, n) => `${name}, ${n}`}
          cardLabels={(d) => ({
            run: d.run_number ? t("Run {n}", { n: d.run_number }) : t("No run yet"),
            action: colAction(BOARD_COLS[d.step - 1]),
            notScored: t("Not scored yet"),
            ruler: t("Score against the 70 and 85 gates"),
            delta: d.composite_score !== null && d.previous_score !== null ? (d.composite_score - d.previous_score >= 0 ? "+" : "") + (Math.round((d.composite_score - d.previous_score) * 10) / 10) : undefined,
          })}
          onAction={(d) => { const r = rows.find((x) => x.module === d.module); if (r) router.push(href(d.step === 3 ? `${objectPath(r, systems)}/clean` : objectPath(r, systems))); }}
          cardHref={(d) => { const r = rows.find((x) => x.module === d.module); return r ? href(objectPath(r, systems)) : undefined; }}
          stepLabel={(step, name) => t("Step {n} of 6, {name}", { n: step, name })}
          empty={(step) => (
            <>
              <p className="mx-cycle-e-t">{emptyReason(BOARD_COLS[step - 1])}</p>
              <Link className="mx-cycle-e-a" href={href(emptyHref(BOARD_COLS[step - 1]))}>{emptyAction(BOARD_COLS[step - 1])}</Link>
            </>
          )}
        />
      ) : <EmptyState heading={t("No objects have run yet")} body={t("Pull an object to see its score here.")} action={<Button href={href("/o")}>{t("Open objects")}</Button>} />}
      <Card title={t("Needs your attention")} sub={att.data ? t("{n} items, most urgent first", { n: items.length }) : undefined}>
        {att.isError ? <ErrorState heading={t("The list could not be loaded")} retryLabel={t("Try again")} onRetry={() => void att.refetch()} />
          : attRows.length ? <MasterList label={t("Attention items")} rows={attRows} selectedId={null} onSelect={(id) => { const it = items.find((x) => x.id === id); if (it) router.push(href(it.href)); }} />
          : <EmptyState heading={t("Nothing needs you")} body={t("No approvals, failures or overdue items are waiting.")} />}
      </Card>
      {scored ? (
        <Card title={t("Readiness map")} sub={t("Every scored object against the 70 and 85 gates.")}>
          <ReadinessMap items={rows.filter((r) => r.composite_score !== null).map((r) => ({ module: r.module, label: r.label, composite_score: r.composite_score as number }))} ariaLabel={t("Readiness of every object")} zoneLabels={{ stop: t("At risk"), watch: t("Cap at 85"), go: t("Go") }} />
        </Card>
      ) : null}
      {marks.length ? (
        <Card title={t("Where every object stands")} sub={t("Gates at 70 and 85. A hollow mark is the measured score before a cap.")}>
          <ScoreRuler marks={marks} labels={labels} ariaLabel={t("Score of every object against the gates")} />
        </Card>
      ) : null}
    </div>
  );
}
