"use client";

import { formatDate } from "@/lib/format";
import { systemTypeText } from "@/lib/v2/labels";
import Link from "next/link";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCurrentUser } from "@/context/auth-context";
import { getAttention } from "@/lib/api/v2/attention";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { startObjects, usePortfolio } from "@/lib/api/next/portfolio";
import { useLandscape } from "@/lib/v2/queries";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { DASH, int } from "@/lib/v2/score";
import { relTime } from "@/lib/v2/format";
import {
  Button, Card, Confirm, EmptyState, ErrorState, MasterList, PageHeader, ScoreRuler, Skeleton, useAletheiaScope, useStacked, useToast,
  type RulerMark, type Severity,
} from "@/ui/kit";
import { objectPath } from "./links";
import { FlowBoard } from "./FlowBoard";

const sevLabel = (s: string): string => (s === "critical" ? t("Critical") : s === "high" ? t("High") : s === "medium" ? t("Medium") : s === "low" ? t("Low") : t("Info"));
const toneOf = (n: number | null): "go" | "watch" | "stop" => (n === null ? "stop" : n >= 85 ? "go" : n >= 70 ? "watch" : "stop");
const greeting = (): string => { const h = new Date().getHours(); return h < 12 ? t("Good morning") : h < 18 ? t("Good afternoon") : t("Good evening"); };

const RULER_ROWS = 12;
const MOVED_ROWS = 8;

/** The first screen, the Flowboard: one column per clean-cycle step, one card per object, then what needs a person and what moved. */
export function Home() {
  useInterfaceLang();
  const fx = useFixture();
  const router = useRouter();
  const qc = useQueryClient();
  const toast = useToast();
  const stacked = useStacked();
  const me = useCurrentUser();
  const land = useLandscape(null);
  const pf = usePortfolio({}, true);
  const att = useQuery({ queryKey: ["next", "home-attention", fx], queryFn: () => getAttention({}), staleTime: 30_000 });
  const [ask, setAsk] = useState(false);
  const [busy, setBusy] = useState(false);
  const [allMarks, setAllMarks] = useState(false);
  const [allMoved, setAllMoved] = useState(false);
  const href = (p: string) => withFixture(p, fx);

  const rows = pf.data?.objects ?? [];
  const systems = land.data?.systems ?? [];
  const cells = land.data?.cells ?? [];
  const scored = rows.filter((r) => r.composite_score !== null);

  useAletheiaScope({
    key: "home",
    label: t("Asking about all objects"),
    suggestions: [t("What needs me first?"), t("Which objects are closest to ready?")],
    answer: (p) => ({ text: p === t("Which objects are closest to ready?")
      ? [...scored].sort((a, b) => (b.composite_score ?? 0) - (a.composite_score ?? 0)).slice(0, 3).map((r) => `${r.label}: ${Math.round(r.composite_score ?? 0)}`).join("; ") || t("No scored object yet.")
      : att.data?.items[0] ? `${att.data.items[0].title}. ${att.data.items[0].detail}` : t("Nothing needs you right now.") }),
  });

  const pullAll = async () => {
    setBusy(true);
    try {
      const r = await startObjects(rows.map((x) => x.module));
      toast(t("{n} objects queued for a new pull.", { n: r.queued.length }), "good");
      void qc.invalidateQueries({ queryKey: ["next", "portfolio"] });
    } catch {
      toast(t("The pull could not be started."), "bad");
    } finally {
      setBusy(false);
      setAsk(false);
    }
  };

  if (land.isLoading || pf.isLoading) return <Skeleton lines={8} label={t("Loading the home screen")} />;
  if (land.isError || pf.isError) return <ErrorState heading={t("The overview could not be loaded")} retryLabel={t("Try again")} onRetry={() => void Promise.all([land.refetch(), pf.refetch()])} />;

  const strip = land.data?.status_strip;
  const s = land.data?.sentence;
  // Object counts come from the portfolio rows only, so the sentence and the tiles never disagree; the critical count is the landscape's own.
  const held = scored.filter((r) => (r.composite_score ?? 0) < 85).length;
  const sentence = s && rows.length ? t("{held} of {n} objects score under 85, and {crit} critical rules are over their limit.", { held, n: rows.length, crit: s.critical_over_tolerance }) : "";

  const sysName = new Map((land.data?.systems ?? []).map((x) => [x.id, x.name]));
  const ranked = [...scored].sort((a, b) => (a.composite_score ?? 0) - (b.composite_score ?? 0));
  const marks: RulerMark[] = (allMarks ? ranked : ranked.slice(0, RULER_ROWS)).map((r) => ({
    id: r.module + r.system_id,
    label: r.system_id && sysName.get(r.system_id) ? t("{object} in {system}", { object: r.label, system: sysName.get(r.system_id) as string }) : r.label,
    shown: r.composite_score ?? 0,
    measured: r.capped ? r.measured_score : null, tone: toneOf(r.composite_score),
    // DQS caps: one critical failure holds the score at 85, two or more at 70.
    caption: r.capped && r.composite_score != null ? (r.composite_score <= 70 ? t("Held at the 70 gate by 2 or more critical rules") : t("Held at the 85 gate by 1 critical rule")) : undefined,
    href: href(objectPath(r, systems)),
  }));
  const labels = { atRisk: t("At risk"), go: t("Go"), cap70: t("Cap at 70"), cap85: t("Cap at 85"), measured: (n: number) => t("Measured {n}", { n }) };

  const movedAll = rows.filter((r) => r.resolved + r.new_issues + r.regressed > 0).sort((a, b) => b.resolved + b.new_issues + b.regressed - (a.resolved + a.new_issues + a.regressed));
  const moved = allMoved ? movedAll : movedAll.slice(0, MOVED_ROWS);
  const maxMove = Math.max(1, ...moved.map((r) => Math.max(r.resolved, r.new_issues + r.regressed)));

  const items = att.data?.items ?? [];
  const attRows = items.slice(0, 8).map((i) => ({
    id: i.id,
    severity: (["critical", "high", "medium", "low"].includes(i.severity) ? i.severity : "low") as Severity,
    severityLabel: sevLabel(i.severity),
    text: `${i.title}. ${i.detail}`,
    countLabel: i.action_label,
  }));

  const ready = scored.length - held;
  const none = rows.length - scored.length;
  const openWork = cells.reduce((n, c) => n + (c.open_work ?? 0), 0);
  return (
    <div className="mx-home">
      <PageHeader
        title={t("Where every object is in the clean cycle")}
        crumbs={[{ label: t("Home") }]}
        meta={[
          me?.name ? t("{greeting}, {name}", { greeting: greeting(), name: me.name.split(" ")[0] }) : null,
          strip?.run_at ? t("Last run {when}", { when: formatDate(strip.run_at, "datetime") }) : null,
          strip?.licence_valid_to ? t("Licence valid to {d}", { d: formatDate(strip.licence_valid_to, "date") }) : null,
        ]}
        actions={<>
          <Button variant="secondary" onClick={() => setAsk(true)} disabled={!rows.length || busy}>{t("Pull every object")}</Button>
          <Button variant="secondary" href={href("/o")}>{t("All objects")}</Button>
        </>}
      />
      <p className="mx-home-sub">
        {t("Each column is a step. Move an object right until it loads.")}{" "}
        {strip?.records_checked != null && strip?.rules_measured != null ? t("Latest run checked {r} records against {n} rules.", { r: int(strip.records_checked), n: int(strip.rules_measured) }) : null}
        {sentence ? ` ${sentence}` : null}
      </p>

      <div className="mx-fb-kpis">
        <div className="mx-fb-kpi"><span className="mx-fb-kpi-n" data-tone={s && s.critical_over_tolerance ? "stop" : undefined}>{s ? int(s.critical_over_tolerance) : DASH}</span><span className="mx-fb-kpi-l">{t("critical rules failing")}</span></div>
        <Link className="mx-fb-kpi" href={href("/work")}><span className="mx-fb-kpi-n">{cells.length ? int(openWork) : DASH}</span><span className="mx-fb-kpi-l">{t("open work items")}</span></Link>
        <div className="mx-fb-kpi mx-fb-kpi-wide">
          <span className="mx-fb-kpi-l">{t("{n} objects in licensed scope", { n: rows.length })}</span>
          <span className="mx-fb-stack" role="img" aria-label={t("{a} ready, {b} held under 85, {c} not scored", { a: ready, b: held, c: none })}>
            {ready ? <i data-tone="go" style={{ flexGrow: ready }} /> : null}
            {held ? <i data-tone="watch" style={{ flexGrow: held }} /> : null}
            {none ? <i data-tone="none" style={{ flexGrow: none }} /> : null}
          </span>
          <span className="mx-fb-kpi-l">{t("{a} ready, {b} held, {c} not scored", { a: ready, b: held, c: none })}</span>
        </div>
      </div>

      {rows.length ? <FlowBoard rows={rows} systems={systems} sysName={sysName} href={href} />
        : <EmptyState heading={t("No licensed object yet")} body={t("Connect a system and pull an object to put it on the board.")} action={<Button href={href("/s/new")}>{t("Connect a system")}</Button>} />}

      <Card title={t("Needs your attention")} sub={att.data ? t("{n} items, most urgent first", { n: items.length }) : undefined}>
        {att.isError ? <ErrorState heading={t("The list could not be loaded")} retryLabel={t("Try again")} onRetry={() => void att.refetch()} />
          : attRows.length ? <MasterList label={t("Attention items")} rows={attRows} selectedId={null} onSelect={(id) => { const it = items.find((x) => x.id === id); if (it) router.push(href(it.href)); }} />
          : <EmptyState heading={t("Nothing needs you")} body={t("No approvals, failures or overdue items are waiting.")} />}
      </Card>

      <Card title={t("Where every object stands")} sub={t("Gates at 70 and 85. A hollow mark is the measured score before a cap.")}>
        {scored.length > RULER_ROWS ? <p className="mx-muted">{allMarks ? t("All {n} objects, lowest score first.", { n: scored.length }) : t("The {k} lowest of {n} objects.", { k: RULER_ROWS, n: scored.length })} <Button variant="ghost" onClick={() => setAllMarks((v) => !v)}>{allMarks ? t("Show fewer") : t("Show all {n}", { n: scored.length })}</Button></p> : null}
        {marks.length ? <ScoreRuler marks={marks} labels={labels} ariaLabel={t("Score of every object against the gates")} from={stacked ? 50 : 0} /> : <EmptyState heading={t("No objects have run yet")} body={t("Pull an object to see its score here.")} action={<Button href={href("/o")}>{t("Open objects")}</Button>} />}
      </Card>


      <div className="mx-home-panels">
        <Card title={t("What moved since the last run")} sub={t("Resolved issues against new and regressed ones, per object.")}>
          {movedAll.length > MOVED_ROWS ? <p className="mx-muted">{allMoved ? t("All {n} objects, most movement first.", { n: movedAll.length }) : t("The {k} objects that moved most, of {n}.", { k: MOVED_ROWS, n: movedAll.length })} <Button variant="ghost" onClick={() => setAllMoved((v) => !v)}>{allMoved ? t("Show fewer") : t("Show all {n} objects", { n: movedAll.length })}</Button></p> : null}
          {moved.length ? (
            <ul className="mx-home-div" aria-label={t("Change per object")}>
              {moved.map((r) => (
                <li key={r.module + r.system_id}>
                  <span>{r.label}{r.system_id && sysName.get(r.system_id) ? <span className="mx-home-sub">{sysName.get(r.system_id)}</span> : null}</span>
                  <span className="mx-home-divbar" role="img" aria-label={t("{a} resolved, {b} new or regressed", { a: r.resolved, b: r.new_issues + r.regressed })}>
                    <i data-side="new" style={{ inlineSize: `${((r.new_issues + r.regressed) * 50) / maxMove}%` }} />
                    <i data-side="fixed" style={{ inlineSize: `${(r.resolved * 50) / maxMove}%` }} />
                  </span>
                  <span className="mx-home-v">{`+${r.resolved} / -${r.new_issues + r.regressed}`}</span>
                </li>
              ))}
            </ul>
          ) : <EmptyState heading={t("Nothing moved")} body={t("No issue was resolved, opened or regressed since the last run.")} />}
        </Card>
        <Card title={t("Systems")} sub={strip?.licence_valid_to ? t("Licence valid to {d}", { d: formatDate(strip.licence_valid_to, "date") }) : undefined}>
          {systems.length ? (
            <ul className="mx-home-sys" aria-label={t("Connected systems")}>
              {systems.map((x) => (
                <li key={x.id}>
                  <span>{x.name}<span className="mx-home-sub">{[systemTypeText(x.system_type), x.version, x.client && t("client {c}", { c: x.client })].filter(Boolean).join(", ")}</span><span className="mx-home-sub">{x.last_extracted_at ? t("Read {when}", { when: relTime(x.last_extracted_at) }) : t("Never extracted")}{x.is_active === false ? `, ${t("Retired")}` : ""}</span></span>
                  <span className="mx-home-v">{x.records == null ? DASH : int(x.records)}</span>
                  <span className="mx-home-pill" data-tone={x.state === "analysed" ? "go" : x.state === "extracted" ? "watch" : "none"}>{x.state === "analysed" ? t("Analysed") : x.state === "extracted" ? t("Extracted") : t("Not extracted")}</span>
                </li>
              ))}
            </ul>
          ) : <EmptyState heading={t("No system connected")} body={t("Connect a system to start.")} action={<Button href={href("/s/new")}>{t("Connect a system")}</Button>} />}
        </Card>
      </div>
      <Confirm open={ask} title={t("Pull every object?")} confirmLabel={t("Pull {n} objects", { n: rows.length })} cancelLabel={t("Cancel")} onConfirm={() => void pullAll()} onCancel={() => setAsk(false)}>
        <p>{t("Every object is read again from its system. This can take a while and is not stopped half way.")}</p>
      </Confirm>
    </div>
  );
}
