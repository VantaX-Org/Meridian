"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { getAttention } from "@/lib/api/v2/attention";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { usePortfolio } from "@/lib/api/next/portfolio";
import { useLandscape } from "@/lib/v2/queries";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { int } from "@/lib/v2/score";
import { AletheiaInline, Button, EmptyState, ErrorState, HfAletheia, PageHeader, StageScore, HfBriefing, HfCycle, HfGates, HfKpis, Skeleton, usePhone, useAletheia, useAletheiaScope, type HfAction, type HfTone } from "@/ui/kit";
import { BOARD_COLS, boardCol, boardStatus, type BoardCol, type BoardStatus } from "./board";
import { objectPath } from "./links";
import { MobileHome } from "../mobile/MobileHome";

const colName = (c: BoardCol): string => ({ pull: t("Pull"), export: t("Export to Excel"), fix: t("Fix"), import: t("Import"), rescore: t("Re-score"), load: t("Load") })[c];
const colAction = (c: BoardCol): string => ({ pull: t("Pull data"), export: t("Export workbook"), fix: t("Open fixes"), import: t("Import workbook"), rescore: t("Re-score"), load: t("Load to target") })[c];
const emptyReason = (c: BoardCol): string => ({ pull: t("No object is waiting for a pull."), export: t("No object is waiting for export."), fix: t("No object is being fixed in Excel."), import: t("No object is waiting for import."), rescore: t("No object is waiting for a new score."), load: t("No object is ready to load.") })[c];
const emptyAction = (c: BoardCol): string => ({ pull: t("Pull an object"), export: t("Open objects"), fix: t("Open objects"), import: t("Import a workbook"), rescore: t("Open objects"), load: t("See what is held") })[c];
const emptyHref = (c: BoardCol): string => (c === "load" ? "/o?zone=held" : "/o");
const toneOf = (n: number): HfTone => (n >= 85 ? "go" : n >= 70 ? "watch" : "stop");

/** Flowboard home: one column per clean-cycle step, one card per object in the column of its current step. */
export function Flowboard() {
  useInterfaceLang();
  const fx = useFixture();
  const land = useLandscape(null);
  const pf = usePortfolio({}, true);
  const att = useQuery({ queryKey: ["next", "home-attention", fx], queryFn: () => getAttention({}), staleTime: 30_000 });
  const aletheia = useAletheia();
  const phone = usePhone();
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
  const ready = count("ready");
  const held = count("held");
  const none = count("none");
  const items = att.data?.items ?? [];
  const top = items[0];
  const fmt = (r: (typeof rows)[number]) => (r.system_id && systems.find((x) => x.id === r.system_id) ? t("{object} in {system}", { object: r.label, system: systems.find((x) => x.id === r.system_id)?.name ?? "" }) : r.label);

  const actions: HfAction[] = [];
  if (ready) actions.push({ id: "load", title: t("Load the {n} ready objects", { n: ready }), sub: t("Score 85 or more"), cta: t("Start load"), href: href("/o?zone=go"), tip: t("Open the objects that are ready to load"), primary: false });
  items.forEach((it) => actions.push({ id: `attn-${it.id}`, title: it.title, sub: it.detail, cta: it.action_label, href: href(it.href), tip: it.action_label, primary: false }));
  if (none) actions.push({ id: "score", title: t("Score the {n} objects not yet scored", { n: none }), sub: t("Pull to score"), cta: t("Score now"), href: href("/o?zone=none"), tip: t("Open the objects that have no score yet") });

  const gateRows = rows.filter((r) => r.composite_score !== null).sort((a, b) => (b.composite_score ?? 0) - (a.composite_score ?? 0)).slice(0, 10).map((r) => {
    const now = r.composite_score as number;
    const d = r.previous_score === null ? null : Math.round((now - r.previous_score) * 10) / 10;
    return { id: r.module + (r.system_id ?? ""), name: fmt(r), now, before: r.previous_score, tone: toneOf(now), delta: d === null ? "" : (d >= 0 ? "+" : "") + d, href: href(objectPath(r, systems)), tip: t("Open {object}", { object: r.label }) };
  });

  const sev = ["critical", "high", "medium", "low"] as const;
  const sevName = { critical: t("Critical"), high: t("High"), medium: t("Medium"), low: t("Low") };
  const bars = sev.map((k) => ({ id: k, label: sevName[k], value: items.filter((i) => i.severity === k).length })).filter((b) => b.value > 0).map((b) => ({ ...b, shown: String(b.value) }));
  const evidence = [strip?.records_checked != null ? t("{n} records checked", { n: int(strip.records_checked) }) : null, strip?.rules_measured != null ? t("{n} rules measured", { n: int(strip.rules_measured) }) : null, items.length ? t("{n} open items", { n: items.length }) : null].filter((x): x is string => x !== null);
  const aiActions = [top ? { id: "a1", label: top.action_label, href: href(top.href), tip: top.title } : null, { id: "a2", label: t("Open all findings"), href: href("/work/findings"), tip: t("Open every finding, most urgent first") }].filter((x): x is { id: string; label: string; href: string; tip: string } => x !== null);

  const col = (c: BoardCol, i: number) => ({
    id: c, index: i + 1, name: colName(c),
    cards: rows.filter((r) => boardCol(r) === c).map((r) => ({
      id: r.module + (r.system_id ?? ""), name: fmt(r), score: r.composite_score === null ? null : r.composite_score,
      tone: (r.composite_score === null ? "none" : toneOf(r.composite_score)) as HfTone | "none",
      sub: r.run_number ? t("Run {n}", { n: r.run_number }) : t("No run yet"), who: r.owner,
      cta: colAction(c), href: href(c === "fix" ? `${objectPath(r, systems)}/clean` : objectPath(r, systems)), tip: t("Open {object}", { object: r.label }),
    })),
    empty: <><span>{emptyReason(c)}</span> <Link className="mx-cycle-e-a" href={href(emptyHref(c))}>{emptyAction(c)}</Link></>,
  });

  if (!rows.length) return <EmptyState heading={t("No objects have run yet")} body={t("Pull an object to see its score here.")} action={<Button href={href("/o")}>{t("Open objects")}</Button>} />;

  const scoredRows = rows.filter((r) => r.composite_score !== null);
  const mean = scoredRows.length ? scoredRows.reduce((n, r) => n + (r.composite_score as number), 0) / scoredRows.length : null;
  const lead = actions[0];
  const field = [...rows].sort((a, b) => (b.composite_score ?? -1) - (a.composite_score ?? -1)).map((r) => ({
    id: r.module + (r.system_id ?? ""), label: `${fmt(r)}: ${r.composite_score === null ? t("Not scored yet") : Math.round(r.composite_score)}`,
    tone: (r.composite_score === null ? "none" : toneOf(r.composite_score) === "go" ? "go" : toneOf(r.composite_score) === "watch" ? "watch" : "stop") as "go" | "watch" | "stop" | "none", href: href(objectPath(r, systems)),
  }));

  if (phone) {
    const title = scored ? t("{r} of {n} objects are ready to load. {h} are held under 85.", { r: ready, n: rows.length, h: held }) : t("No object has a score yet. Pull one to start.");
    const worst = [...rows].sort((a, b) => (a.composite_score ?? 101) - (b.composite_score ?? 101)).slice(0, 8).map((r) => ({
      id: r.module + (r.system_id ?? ""), name: fmt(r), score: r.composite_score,
      tone: (r.composite_score === null ? "none" : toneOf(r.composite_score)) as "go" | "watch" | "stop" | "none", href: href(objectPath(r, systems)),
    }));
    return <MobileHome title={title} mean={mean} scored={scoredRows.length} field={field} objects={worst} lead={lead ? { title: lead.title, sub: lead.sub ?? "", cta: lead.cta, href: lead.href, tip: lead.tip ?? lead.cta } : null} />;
  }

  return (
    <div className="mx-hf mx-home">
      <PageHeader variant="stage" title={scored ? t("{r} of {n} objects are ready to load. {h} are held under 85.", { r: ready, n: rows.length, h: held }) : t("No object has a score yet. Pull one to start.")} context={t("Portfolio")}
        meta={[strip?.records_checked != null && strip.rules_measured != null ? t("{n} records checked against {r} rules", { n: int(strip.records_checked), r: int(strip.rules_measured) }) : null]}
        visual={<StageScore value={mean} label={t("Portfolio score")} naLabel={t("n/a")} caption={t("Average of {n} scored objects", { n: scoredRows.length })} field={field} fieldLabel={t("Every object, coloured by its gate")} />}
        actions={lead ? <Button variant="primary" size="xl" href={lead.href} title={lead.tip}>{lead.cta}</Button> : undefined} />
      <AletheiaInline variant="strip" title={t("Aletheia")} scope={t("Asking about all objects")} question={null}
        answer={top ? [`${top.title}. ${top.detail}`] : []} empty={t("Nothing needs you right now.")} evidenceLabel={t("Evidence")} evidence={[]}
        actions={aiActions.map((a) => ({ ...a, title: a.tip }))} askLabel={t("Ask Aletheia about all objects")} askPlaceholder={t("Ask Aletheia")} askButton={t("Ask")} onAsk={(q) => { aletheia.setOpen(true); aletheia.ask(q); }} />
      <div className="mx-hf-top">
        <HfBriefing
          date={new Intl.DateTimeFormat(undefined, { weekday: "long", day: "numeric", month: "long", year: "numeric" }).format(new Date())}
          headline={scored ? t("{r} of {n} objects are ready to load. {h} are held under 85.", { r: ready, n: rows.length, h: held }) : t("No object has a score yet. Pull one to start.")}
          lead={strip?.records_checked != null && strip.rules_measured != null ? t("Latest run checked {n} records against {r} rules.", { n: int(strip.records_checked), r: int(strip.rules_measured) }) : t("Each column is a step. Move an object right until it loads.")}
          nextTitle={t("What to do next")}
          actions={actions}
          more={{ all: t("Show all {n}", { n: actions.length }), allTip: t("Show every action that needs you"), fewer: t("Show fewer"), fewerTip: t("Show only the first three actions") }}
        />
        <HfGates
          title={t("Readiness against the gates")} sub={t("Gates at 70 and 85. Previous run against latest run.")}
          legendBefore={t("Previous run")} legendNow={t("Latest run")} gateLabel={(n) => String(n)}
          rows={gateRows} empty={t("No object has a score yet. Pull one to start.")}
          unscoredLabel={t("Not scored yet")}
          unscored={rows.filter((r) => r.composite_score === null).map((r) => ({ id: r.module + (r.system_id ?? ""), label: fmt(r), code: r.module, href: href(objectPath(r, systems)) }))}
        />
        <HfAletheia
          title={t("Aletheia")} scope={t("Asking about all objects")}
          finding={top ? `${top.title}. ${top.detail}` : t("Nothing needs you right now.")}
          bars={bars} evidence={evidence} actions={aiActions}
          askPlaceholder={t("Ask Aletheia")} askLabel={t("Ask Aletheia about all objects")}
          onAsk={(q) => { aletheia.setOpen(true); aletheia.ask(q); }}
        />
      </div>
      <HfKpis label={t("Portfolio at a glance")} cells={[
        { id: "ready", label: t("Ready to load"), value: scored ? `${ready} / ${rows.length}` : "-", href: href("/o?zone=go"), seg: { go: ready, watch: held, none } },
        { id: "crit", label: t("Critical rules over limit"), value: land.data?.sentence ? int(land.data.sentence.critical_over_tolerance) : "-", tone: land.data?.sentence && land.data.sentence.critical_over_tolerance > 0 ? "stop" : undefined, href: href("/work/findings?severity=critical") },
        { id: "work", label: t("Open work"), value: cells.length ? int(cells.reduce((n, c) => n + (c.open_work ?? 0), 0)) : "-", href: href("/work") },
        { id: "none", label: t("Not scored yet"), value: int(none), note: t("Pull to score"), href: href("/o?zone=none") },
      ]} />
      <HfCycle title={t("The clean cycle")} sub={t("Each column is a step. Move an object right until it loads.")} notScored={t("Not scored yet")} columns={BOARD_COLS.map(col)} />
      {pf.isError || att.isError ? <ErrorState heading={t("The list could not be loaded")} retryLabel={t("Try again")} onRetry={() => void att.refetch()} /> : null}
    </div>
  );
}
