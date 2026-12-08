"use client";

import { useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { downloadWorkbook, downloadWorkbooks, startObjects, usePortfolio, type CycleStep, type PortfolioRow } from "@/lib/api/next/portfolio";
import { useLandscape } from "@/lib/v2/queries";
import { useCurrentUser } from "@/context/auth-context";
import { NoObjectsAssigned } from "./Home";
import { useRunParam } from "@/lib/v2/hooks";
import type { LandscapeCell } from "@/lib/api/v2/types";
import { formatInt } from "@/lib/format";
import { exportObject, exportObjects } from "@/lib/api/v2/object-records";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { countryLabel, countryName, countryNote } from "@/lib/v2/country";
import { ObjectModeSwitch } from "@/ui/screens/object/ObjectModeSwitch";
import { AletheiaInline, BarList, Button, Card, Chip, Confirm, CountryCell, CycleStepper, DataTable, EmptyState, ErrorState, FieldChip, PageHeader, PrevLatestMap, StageScore, ScoreGateBar, ScreenTabs, Search, Skeleton, TableSpark, useAletheia, useAletheiaScope, useToast, ExportMenu } from "@/ui/kit";
import { inZone, zoneCounts, ZONES, type Zone } from "./board";
import { actionLabel, cycleHints, objectPath, sevOfScore, STEPS, stepLabel } from "./links";

const SHOWN_MAX = 50;
// The countries the portfolio reports; a row without one shows n/a.
const COUNTRIES = ["ZAF", "NAM", "BWA", "MOZ"];

/** Every object at its newest run: search, filter by cycle step, then open, download its workbook or pull it again. */
export function Objects() {
  useInterfaceLang();
  const fx = useFixture();
  const me = useCurrentUser();
  const qc = useQueryClient();
  const toast = useToast();
  const [q, setQ] = useState("");
  const [step, setStep] = useState<CycleStep | null>(null);
  const [pick, setPick] = useState<string | null>(null);
  const [keys, setKeys] = useState<string[]>([]);
  const [ask, setAsk] = useState(false);
  const [runAll, setRunAll] = useState(false);
  const [steward, setSteward] = useState("");
  const router = useRouter();
  const zp = useSearchParams().get("zone");
  const zone: Zone | null = zp === "go" || zp === "watch" || zp === "stop" || zp === "held" || zp === "none" ? zp : null;
  const setZone = (z: Zone | null) => router.replace(withFixture(z ? `/o?zone=${z}` : "/o", fx));
  const pf = usePortfolio({ q, step: step ?? undefined }, true);
  const all = usePortfolio({}, true);
  const pinned = useRunParam();
  const land = useLandscape(pinned);
  const systems = land.data?.systems ?? [];
  const cells = land.data?.cells ?? [];
  const nameOf = (m: string) => land.data?.objects.find((o) => o.module === m)?.label ?? m;
  const sysOf = (id: string) => systems.find((s) => s.id === id)?.name ?? t("n/a");
  const zc = zoneCounts(all.data?.objects ?? []);
  const rows = useMemo(() => (pf.data?.objects ?? []).filter((r) => inZone(r, zone) && (!steward || (r.owner ?? "") === steward)), [pf.data, zone, steward]);
  const key = (r: PortfolioRow) => `${r.system_id}/${r.module}`;
  const sel = rows.find((r) => key(r) === pick) ?? null;
  const sysName = (r: PortfolioRow) => systems.find((s) => s.id === r.system_id)?.name ?? t("n/a");
  const href = (p: string) => withFixture(p, fx);

  const ai = useAletheia();
  const scored = (all.data?.objects ?? []).filter((r) => r.composite_score !== null);
  // Records-weighted score per country over every object that reports countries.
  const byCountry = useMemo(() => {
    const m = new Map<string, { w: number; s: number; n: number }>();
    for (const r of all.data?.objects ?? []) for (const c of r.by_country ?? []) {
      if (c.score === null || c.score === undefined) continue;
      const w = Math.max(c.records ?? 0, 1), e = m.get(c.country) ?? { w: 0, s: 0, n: 0 };
      m.set(c.country, { w: e.w + w, s: e.s + c.score * w, n: e.n + 1 });
    }
    return [...m.entries()].map(([code, e]) => ({ code, score: e.s / e.w, n: e.n })).sort((x, y) => x.score - y.score);
  }, [all.data]);
  const weakest = byCountry[0] ?? null;
  const worstObj = [...scored].sort((x, y) => (x.composite_score ?? 0) - (y.composite_score ?? 0))[0] ?? null;

  useAletheiaScope({
    key: "objects",
    label: t("Asking about all objects"),
    suggestions: [t("Which objects are not ready?"), t("Which country holds my objects back?")],
    answer: () => {
      const bad = rows.filter((r) => r.readiness === "fail").slice(0, 5).map((r) => r.label);
      return { text: bad.length ? t("Not ready: {list}.", { list: bad.join(", ") }) : t("Every object in this list is ready or close.") };
    },
  });

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    try { await fn(); toast(ok, "good"); void qc.invalidateQueries({ queryKey: ["next", "portfolio"] }); } catch { toast(t("That did not work. Try again."), "bad"); }
    setAsk(false);
  };

  const counts = (s: CycleStep) => (all.data?.objects ?? []).filter((r) => (r.step ?? "pull") === s).length;

  if (me?.objects && me.objects.length === 0) return <NoObjectsAssigned />;

  const first = all.data?.objects[0] ?? null;
  // The picked row, else the first object: "Object detail" opens what the user chose, not always the same one.
  const open = sel ?? first;
  const paired = (all.data?.objects ?? []).find((r) => r.cycle?.parent_run) ?? null;
  const owners = [...new Set((all.data?.objects ?? []).map((r) => r.owner).filter((o): o is string => !!o))].sort();
  const under = zc.watch + zc.stop;
  const headline = all.data?.objects.some((r) => r.composite_score !== null)
    ? t("{r} objects are ready to load. {u} are under 85, and {h} of those are held.", { r: zc.go, u: under, h: zc.stop })
    : t("No object has a score yet.");
  const weakLine = weakest
    ? t("{country} scores lowest, at {score}, across {n} objects. The weakest object overall is {object}, at {os}.", { country: countryName(weakest.code), score: Math.round(weakest.score), n: weakest.n, object: worstObj?.label ?? "", os: Math.round(worstObj?.composite_score ?? 0) })
    : null;

  return (
    <>
      <PageHeader
        variant="stage"
        visual={<StageScore value={scored.length ? scored.reduce((n, r) => n + (r.composite_score as number), 0) / scored.length : null} label={t("Portfolio score")} naLabel={t("n/a")} caption={t("Average of {n} scored objects", { n: scored.length })} fieldLabel={t("Every object, coloured by its gate")}
          field={[...(all.data?.objects ?? [])].sort((a, b) => (b.composite_score ?? -1) - (a.composite_score ?? -1)).map((r) => ({ id: key(r), label: `${r.label}: ${r.composite_score === null ? t("Not scored yet") : Math.round(r.composite_score)}`, tone: r.composite_score === null ? "none" as const : r.composite_score >= 85 ? "go" as const : r.composite_score >= 70 ? "watch" as const : "stop" as const, href: href(objectPath(r, systems)) }))} />}
        title={headline}
        crumbs={[{ label: t("Objects") }]}
        meta={[t("{n} assigned to you, latest run of each", { n: all.data?.total ?? 0 }), pinned ? t("Pinned to one run") : null]}
        tabs={<ScreenTabs label={t("Objects views")} active="all" tabs={[
          { id: "all", label: t("All objects"), href: href("/o"), title: t("Every object at its latest run") },
          { id: "detail", label: t("Object detail"), href: open ? href(objectPath(open, systems)) : null, title: open ? t("Open {object}", { object: open.label }) : t("No object to open yet") },
          { id: "paired", label: t("Paired run"), href: paired?.cycle?.parent_run ? href(`/run/${paired.cycle.parent_run}/vs/${paired.version_id}`) : null, title: paired ? t("Compare {object} with the run it was cleaned from", { object: paired.label }) : t("No object has a paired run yet") },
        ]} />}
        lead={t("Each object is at its newest run. Hollow dot: previous run. Solid dot: latest run.")}
        actions={<>
          <ExportMenu triggerLabel={t("Export this list")} formats={[
            { id: "xlsx", label: t("Excel workbooks"), hint: t("One cleaning workbook per object") },
            { id: "scores-xlsx", label: t("Scores as Excel"), hint: t("One row per object with its score in the run") },
            { id: "scores-csv", label: t("Scores as CSV"), hint: t("One row per object with its score in the run") },
          ]} disabled={!rows.length} tip={rows.length ? undefined : t("There are no objects to export.")} count={rows.length} summary={rows.length > SHOWN_MAX ? t("Narrow the list to {n} objects or fewer.", { n: SHOWN_MAX }) : undefined}
            onExport={(f) => {
              if (f === "scores-xlsx" || f === "scores-csv") return exportObjects(pinned ?? "latest", f === "scores-csv" ? "csv" : "xlsx");
              if (rows.length > SHOWN_MAX) return Promise.reject(new Error(t("Narrow the list to {n} objects or fewer.", { n: SHOWN_MAX })));
              return downloadWorkbooks(rows);
            }} />
          <Button variant="secondary" href={href("/s")} title={t("Open systems to pull an object that is not in this list yet")}>{t("Pull a new object")}</Button>
          <Button variant="primary" size="xl" onClick={() => setRunAll(true)} disabled={!(all.data?.objects.length)} title={t("Pull and score every object in this list as a new run")}>{t("Start portfolio run")}</Button>
        </>}
      />
      <AletheiaInline variant="strip" title={t("Aletheia readout")} scope={t("Scoped to all {n} objects", { n: all.data?.total ?? 0 })} question={null} answer={weakLine ? [weakLine] : []}
        empty={t("No object reports scores by country yet, so there is nothing to compare.")} evidenceLabel={t("Evidence")} evidence={[]}
        actions={[...(worstObj ? [{ id: "open", label: t("Open {object}", { object: worstObj.label }), href: href(objectPath(worstObj, systems)), title: t("Open the object with the lowest score") }] : []), { id: "chat", label: t("Ask Aletheia more"), onClick: () => ai.setOpen(true), title: t("Open the chat scoped to all objects") }]}
        askLabel={t("Ask about all objects")} askPlaceholder={t("Ask about all {n} objects", { n: all.data?.total ?? 0 })} askButton={t("Ask")} onAsk={(q) => void ai.ask(q)} />
      {pinned ? (
        <p className="mx-muted" role="status" data-testid="objects-pinned">
          {t("Pinned to one run. Pinned scores come from that run only.")} <a href={href("/o")}>{t("Show each object at its newest run")}</a>
        </p>
      ) : null}
      {pinned ? (
        land.isLoading ? <Skeleton lines={8} label={t("Loading objects")} />
          : land.isError ? <ErrorState heading={t("The objects could not be loaded")} retryLabel={t("Try again")} onRetry={() => void land.refetch()} />
          : !cells.length ? <EmptyState heading={t("No object has a finished run yet, so there is nothing to score.")} body={t("Extract a system and run an analysis to score its objects.")} action={<Button href={href("/s")}>{t("Open systems")}</Button>} />
          : (
            <DataTable<LandscapeCell>
              id="objects-pinned"
              viewMenu
              label={t("Objects in the pinned run")}
              rows={cells}
              rowKey={(c) => `${c.system_id}/${c.module}`}
              height={440}
              columns={[
                { key: "label", label: t("Object"), sort: (c) => nameOf(c.module), render: (c) => <><a href={href(`${objectPath(c, systems)}?run=${encodeURIComponent(c.run_id)}`)}>{nameOf(c.module)}</a> <FieldChip code={c.module} /></> },
                { key: "system", label: t("System"), sort: (c) => sysOf(c.system_id), render: (c) => sysOf(c.system_id) },
                { key: "score", label: t("Score"), align: "end", sort: (c) => c.score ?? -1, render: (c) => <span className="mx-num">{c.score === null ? t("n/a") : Math.round(c.score)}</span> },
                { key: "records", label: t("Records checked"), align: "end", sort: (c) => c.records_checked ?? -1, render: (c) => <span className="mx-num">{c.records_checked === null ? t("n/a") : formatInt(c.records_checked)}</span> },
              ]}
            />
          )
      ) : <>
      {scored.length ? (
        <div className="mx-objgrid">
          <Card title={t("Readiness map")} sub={t("Hollow dot: previous run. Solid dot: latest run.")}>
            <PrevLatestMap ariaLabel={t("Readiness of every object, previous and latest run")} axis={{ held: t("70, held below"), ready: t("85, ready for load") }}
              items={scored.map((r) => ({ id: key(r), label: r.label, previous: r.previous_score, latest: r.composite_score as number, href: href(objectPath(r, systems)) }))} />
          </Card>
          <AletheiaInline
            title={t("Aletheia")} scope={t("Scoped to all {n} objects", { n: all.data?.total ?? 0 })}
            question={t("Which country holds my objects back?")} empty={t("No object reports scores by country yet, so there is nothing to compare.")}
            answer={weakLine ? [weakLine] : []}
            evidenceLabel={t("Evidence")}
            evidence={[...(worstObj ? [{ id: "obj", label: `${worstObj.label} ${worstObj.module}`, href: href(objectPath(worstObj, systems)) }] : []), ...byCountry.slice(0, 3).map((c) => ({ id: c.code, label: countryLabel(c.code) }))]}
            actions={[
              ...(worstObj ? [{ id: "open", label: t("Open {object}", { object: worstObj.label }), href: href(objectPath(worstObj, systems)), title: t("Open the object with the lowest score") }] : []),
              { id: "chat", label: t("Ask Aletheia more"), onClick: () => ai.setOpen(true), title: t("Open the chat scoped to all objects") },
            ]}
            askLabel={t("Ask about all objects")} askPlaceholder={t("Ask about all {n} objects", { n: all.data?.total ?? 0 })} askButton={t("Ask")}
            onAsk={(q) => void ai.ask(q)}>
            {byCountry.length ? <BarList label={t("Score by country")} items={byCountry.map((c) => ({ id: c.code, label: countryLabel(c.code), value: Math.round(c.score), display: String(Math.round(c.score)), sev: sevOfScore(c.score) }))} max={100} /> : null}
          </AletheiaInline>
        </div>
      ) : null}
      <Card title={t("Object by country, against the gates")} sub={t("Score against the 70 and 85 gates, then each country's score.")}>
        <Search value={q} onChange={setQ} label={t("Search objects")} clearLabel={t("Clear search")} placeholder={t("Search by object name")} />
        <div className="mx-chips" role="group" aria-label={t("Filter by score")}>
          <Chip selected={zone === null} onClick={() => setZone(null)} count={zc.all}>{t("All")}</Chip>
          {ZONES.map((z) => <Chip key={z} selected={zone === z} onClick={() => setZone(z)} count={zc[z]}>{z === "go" ? t("Ready") : z === "watch" ? t("Under 85") : z === "stop" ? t("Held below 70") : t("Not scored")}</Chip>)}
          <label className="mx-objsel">{t("Steward")} <select value={steward} onChange={(e) => setSteward(e.target.value)} title={t("Show one steward's objects")}><option value="">{t("All stewards")}</option>{owners.map((o) => <option key={o} value={o}>{o}</option>)}</select></label>
          <label className="mx-objsel">{t("Cycle step")} <select value={step ?? ""} onChange={(e) => setStep((e.target.value || null) as CycleStep | null)} title={t("Show objects at one cycle step")}><option value="">{t("All steps")}</option>{STEPS.map((s) => <option key={s} value={s}>{stepLabel(s)} ({counts(s)})</option>)}</select></label>
        </div>
      </Card>
      {pf.isLoading ? <Skeleton lines={8} label={t("Loading objects")} />
        : pf.isError ? <ErrorState heading={t("The objects could not be loaded")} retryLabel={t("Try again")} onRetry={() => void pf.refetch()} />
        : !rows.length ? <EmptyState heading={t("No object matches")} body={t("Clear the search or the step filter.")} action={<Button onClick={() => { setQ(""); setStep(null); setZone(null); }}>{t("Clear filters")}</Button>} />
        : (
          <DataTable<PortfolioRow>
            id="objects"
            viewMenu
            label={t("Objects")}
            rows={rows}
            rowKey={key}
            selection="multi"
            selectedKeys={keys}
            onSelectedKeys={setKeys}
            bulkActions={[
              { id: "pull", label: t("Pull again"), run: (ks) => void run(() => startObjects(rows.filter((r) => ks.includes(key(r))).map((r) => r.module)), t("Pull queued.")) },
              { id: "xlsx", label: t("Download workbooks"), run: (ks) => { const chosen = rows.filter((r) => ks.includes(key(r))); if (chosen.length > SHOWN_MAX) toast(t("Narrow the list to {n} objects or fewer.", { n: SHOWN_MAX }), "bad"); else void downloadWorkbooks(chosen).catch(() => toast(t("That did not work. Try again."), "bad")); } },
            ]}
            selected={pick}
            onSelect={(r) => setPick(key(r))}
            height={440}
            columns={[
              { key: "label", label: t("Object"), sort: (r) => r.label, render: (r) => <><a href={href(objectPath(r, systems))} onClick={(e) => e.stopPropagation()}><strong>{r.label}</strong></a> <FieldChip code={r.module} /><br /><span className="mx-muted">{sysName(r)}{r.run_number ? `, ${t("Version {n}", { n: r.run_number })}` : ""}</span></> },
              { key: "step", label: t("Cycle step"), sort: (r) => r.step ?? "", render: (r) => <span className="mx-tag">{actionLabel(r)}</span> },
              { key: "mode", label: t("Clean mode"), render: (r) => <ObjectModeSwitch module={r.module} label={r.label} /> },
              { key: "owner", label: t("Steward"), sort: (r) => r.owner ?? "", render: (r) => r.owner ?? t("Not assigned") },
              { key: "score", label: t("Score against the gates"), sort: (r) => r.composite_score ?? -1, render: (r) => <ScoreGateBar score={r.composite_score} empty={t("n/a")} label={r.composite_score === null ? t("n/a") : t("Score {n} against the 70 and 85 gates", { n: Math.round(r.composite_score) })} /> },
              { key: "trend", label: t("Trend"), render: (r) => <TableSpark values={r.trend ?? []} label={t("Score trend over the last runs")} /> },
              ...COUNTRIES.map((c) => ({ key: `c-${c}`, label: countryLabel(c), sort: (r: PortfolioRow) => r.by_country?.find((x) => x.country === c)?.score ?? -1, render: (r: PortfolioRow) => { const e = r.by_country?.find((x) => x.country === c); return <CountryCell score={e?.score} empty={t("n/a")} title={e ? (countryNote({ records: e.records, failing: e.failing_records }) ?? "") : t("No records for this country")} />; } })),
              { key: "next", label: t("Next action"), render: (r) => <a href={href(objectPath(r, systems))} onClick={(e) => e.stopPropagation()} title={t("Open {object}", { object: r.label })}>{actionLabel(r)}</a> },
            ]}
          />
        )}
      <p className="mx-muted">{t("Country cells use the same gates unless a country has its own, set in Setup, Scoring and access. A dash means the object holds no records for that country or has not been scored.")}</p>
      {sel ? (
        <Card title={t("{object} on {system}", { object: sel.label, system: sysName(sel) })} sub={t("Next step: {step}", { step: actionLabel(sel) })}>
          <CycleStepper label={t("Clean cycle")} step={sel.step ?? null} hints={cycleHints(sel)} labels={{ pull: stepLabel("pull"), clean: stepLabel("clean"), upload: stepLabel("upload"), score: stepLabel("score"), compare: stepLabel("compare") }} />
          <div className="mx-links">
            <Button variant="secondary" href={href(objectPath(sel, systems))}>{t("Open object")}</Button>
            <ExportMenu formats={[
              { id: "xlsx", label: t("Excel workbook"), hint: t("The cleaning workbook for this object") },
              { id: "rules-xlsx", label: t("Rule results as Excel"), hint: t("Every rule result for this object in this run") },
              { id: "rules-csv", label: t("Rule results as CSV"), hint: t("Every rule result for this object in this run") },
            ]} onExport={(f) => f === "xlsx" ? downloadWorkbook(sel) : exportObject(sel.module, sel.version_id, f === "rules-csv" ? "csv" : "xlsx")} />
            <Button variant="secondary" onClick={() => setAsk(true)}>{t("Pull again")}</Button>
          </div>
        </Card>
      ) : null}
      </>}
      <Confirm open={runAll} title={t("Start a portfolio run?")} confirmLabel={t("Start run")} cancelLabel={t("Cancel")} onConfirm={() => { setRunAll(false); void run(() => startObjects((all.data?.objects ?? []).map((r) => r.module)), t("Pull queued.")); }} onCancel={() => setRunAll(false)}>
        <p>{t("Every object in this list is read again from its system and scored as a new run.")}</p>
      </Confirm>
      <Confirm open={ask} title={t("Pull {object} again?", { object: sel?.label ?? "" })} confirmLabel={t("Pull now")} cancelLabel={t("Cancel")} onConfirm={() => sel && void run(() => startObjects([sel.module]), t("Pull queued."))} onCancel={() => setAsk(false)}>
        <p>{t("The object is read again from its system and scored as a new run.")}</p>
      </Confirm>
    </>
  );
}
