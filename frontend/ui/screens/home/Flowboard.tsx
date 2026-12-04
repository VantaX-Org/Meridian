"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { getAttention } from "@/lib/api/v2/attention";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { usePortfolio, type PortfolioRow } from "@/lib/api/next/portfolio";
import { useLandscape } from "@/lib/v2/queries";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { int } from "@/lib/v2/score";
import { Badge, Button, Card, EmptyState, ErrorState, KpiStrip, MasterList, PageHeader, ScoreRuler, Skeleton, useAletheiaScope, type RulerMark, type Severity } from "@/ui/kit";
import { BOARD_COLS, boardCol, boardStatus, type BoardCol, type BoardStatus } from "./board";
import { objectPath } from "./links";

const colName = (c: BoardCol): string => ({ pull: t("Pull"), export: t("Export to Excel"), fix: t("Fix"), import: t("Import"), rescore: t("Re-score"), load: t("Load") })[c];
const colAction = (c: BoardCol): string => ({ pull: t("Pull data"), export: t("Export workbook"), fix: t("Open fixes"), import: t("Import workbook"), rescore: t("Re-score"), load: t("Load to target") })[c];
const statusText = (s: BoardStatus): string => (s === "ready" ? t("Ready") : s === "held" ? t("Held under 85") : t("Not scored yet"));
const toneOf = (n: number | null): "go" | "watch" | "stop" => (n === null ? "stop" : n >= 85 ? "go" : n >= 70 ? "watch" : "stop");
const sevLabel = (s: string): string => (s === "critical" ? t("Critical") : s === "high" ? t("High") : s === "medium" ? t("Medium") : s === "low" ? t("Low") : t("Info"));
const statusTone = (s: BoardStatus) => (s === "ready" ? "go" : s === "held" ? "watch" : "neutral");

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
  const byCol = (c: BoardCol): PortfolioRow[] => rows.filter((r) => boardCol(r) === c);

  return (
    <div className="mx-home">
      <PageHeader
        title={t("Where every object is in the clean cycle")}
        crumbs={[{ label: t("Home") }]}
        meta={[t("Each column is a step. Move an object right until it loads."), strip?.records_checked != null && strip.rules_measured != null ? t("Latest run checked {n} records against {r} rules.", { n: int(strip.records_checked), r: int(strip.rules_measured) }) : null]}
      />
      <KpiStrip label={t("Portfolio at a glance")} cells={[
        { label: t("Critical rules over limit"), value: land.data?.sentence ? int(land.data.sentence.critical_over_tolerance) : null },
        { label: t("Open work"), value: cells.length ? int(cells.reduce((n, c) => n + (c.open_work ?? 0), 0)) : null, href: href("/work") },
        { label: t("Objects"), value: int(rows.length), href: href("/o") },
        { label: t("Ready"), value: scored ? int(count("ready")) : null, note: t("Score 85 or more") },
        { label: t("Held under 85"), value: scored ? int(count("held")) : null },
        { label: t("Not scored yet"), value: int(count("none")) },
      ]} />
      <Card title={t("Needs your attention")} sub={att.data ? t("{n} items, most urgent first", { n: items.length }) : undefined}>
        {att.isError ? <ErrorState heading={t("The list could not be loaded")} retryLabel={t("Try again")} onRetry={() => void att.refetch()} />
          : attRows.length ? <MasterList label={t("Attention items")} rows={attRows} selectedId={null} onSelect={(id) => { const it = items.find((x) => x.id === id); if (it) router.push(href(it.href)); }} />
          : <EmptyState heading={t("Nothing needs you")} body={t("No approvals, failures or overdue items are waiting.")} />}
      </Card>
      {marks.length ? (
        <Card title={t("Where every object stands")} sub={t("Gates at 70 and 85. A hollow mark is the measured score before a cap.")}>
          <ScoreRuler marks={marks} labels={labels} ariaLabel={t("Score of every object against the gates")} />
        </Card>
      ) : null}
      {rows.length ? (
        <div className="mx-board" role="list" aria-label={t("Objects by clean cycle step")}>
          {BOARD_COLS.map((c, i) => {
            const list = byCol(c);
            return (
              <section key={c} className="mx-board-col" role="listitem" aria-label={colName(c)}>
                <h2 className="mx-board-h"><span className="mx-board-n">{i + 1}</span>{colName(c)}<span className="mx-board-c mx-num">{list.length}</span></h2>
                {list.map((r, j) => {
                  const s = boardStatus(r);
                  return (
                    <article key={r.module + r.system_id} className="mx-board-card">
                      <h3><Link href={href(objectPath(r, systems))}>{r.label}</Link></h3>
                      <p className="mx-board-dqs"><span className="mx-num" data-band={r.band ?? undefined}>{r.composite_score === null ? "—" : int(r.composite_score)}</span> {t("DQS")}</p>
                      <Badge tone={statusTone(s)}>{statusText(s)}</Badge>
                      <Button variant={j === 0 ? "primary" : "secondary"} href={href(c === "fix" ? `${objectPath(r, systems)}/clean` : objectPath(r, systems))}>{colAction(c)}</Button>
                    </article>
                  );
                })}
              </section>
            );
          })}
        </div>
      ) : <EmptyState heading={t("No objects have run yet")} body={t("Pull an object to see its score here.")} action={<Button href={href("/o")}>{t("Open objects")}</Button>} />}
    </div>
  );
}
