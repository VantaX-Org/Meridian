"use client";

import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { exportFixSheet, postAcceptAll, postDecide } from "@/lib/api/v2/work";
import { draftBatchFromCleaning } from "@/lib/api/v2/batches";
import { useCan } from "@/lib/permissions";
import { errorSentence } from "@/lib/api/v2/client";
import { ExportOptions, useExportOptions } from "@/ui/screens/work/ExportOptions";
import type { WorkRow } from "@/lib/api/v2/types";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { DASH, int, moduleSlug } from "@/lib/v2/score";
import { formatDate } from "@/lib/format";
import { countryLabel } from "@/lib/v2/country";
import { usePortfolio } from "@/lib/api/next/portfolio";
import { useCountryStack } from "@/lib/api/next/depth";
import { useSimulation } from "@/lib/v2/step9-queries";
import { useWorkRows } from "@/lib/v2/work-queries";
import {
  AletheiaInline, BarList, Badge, StackBars, Button, Card, Confirm, DataTable, EmptyState, ErrorState, ExportMenu, FieldChip, HeroSkeleton, PageHeader, ScoreRuler, Sheet, Skeleton, Stepper,
  TabPanel, Tabs, useAletheia, useAletheiaScope, useSheet, useToast, type AletheiaAnswer, type Column,
} from "@/ui/kit";
import { BOARD_COLS, type BoardCol } from "@/ui/screens/home/board";
import { machineValue } from "@/ui/screens/work/fix/fixlib";
import "./objectd.css";
import { ObjectModeSwitch } from "./ObjectModeSwitch";
import { score as fmt } from "./format";
import { useObjectData } from "./useObjectData";
import { useObjectRun } from "./useObjectRun";

const colName = (c: BoardCol): string => ({ pull: t("Pull"), export: t("Export to Excel"), fix: t("Fix"), import: t("Import"), rescore: t("Re-score"), load: t("Load") })[c];
const UNASSIGNED = "unassigned";

interface Owner { id: string; name: string; rows: number; rules: Set<string> }

/** Value with its meaning beside it, or a dash when the ledger does not carry the value. */
const valueText = (v: string | null | undefined, label: string | null | undefined) => (v == null || v === "" ? DASH : label ? `${v} (${label})` : v);

/**
 * Step 3 of the clean cycle for one object: what Meridian fixes by rule (auto-clean), what goes to a person in Excel
 * (grouped by owner), the projected DQS once the auto-clean applies, and the way on to Import.
 */
export function CleanFlow({ system, module }: { system: string; module: string }) {
  useInterfaceLang();
  const fx = useFixture();
  const o = useObjectRun(system, module);
  const d = useObjectData(o);
  const qc = useQueryClient();
  const toast = useToast();
  const sheet = useSheet();
  const chat = useAletheia();
  const href = (p: string) => withFixture(p, fx);
  const [tab, setTab] = useState("auto");
  const [review, setReview] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [draft, setDraft] = useState(false);
  const can = useCan();
  const [busy, setBusy] = useState(false);
  const xo = useExportOptions();
  const [picked, setPicked] = useState<string[] | null>(null);
  const stack = useCountryStack(o.module, o.runId);
  const pf = usePortfolio({}, true);

  const rows = useWorkRows({ module: o.module }, "value", !!o.module);
  const all = useMemo<WorkRow[]>(() => rows.data?.pages.flatMap((p) => p.items) ?? [], [rows.data]);
  const autoRows = useMemo(() => all.filter((r) => machineValue(r) !== null), [all]);
  const personRows = useMemo(() => all.filter((r) => machineValue(r) === null), [all]);
  const autoGroups = useMemo(() => d.groups.filter((g) => Math.min(g.proposed, g.open) > 0), [d.groups]);
  const personGroups = useMemo(() => d.groups.filter((g) => g.open - Math.min(g.proposed, g.open) > 0), [d.groups]);

  // Owners come from the ledger's assignee; a row nobody holds goes to "Unassigned". No country owner is reported per row.
  const owners = useMemo<Owner[]>(() => {
    const m = new Map<string, Owner>();
    for (const r of personRows) {
      const id = r.assigned_to ?? UNASSIGNED;
      const row = m.get(id) ?? { id, name: r.assignee_email ?? r.assigned_to ?? t("Unassigned"), rows: 0, rules: new Set<string>() };
      row.rows += 1;
      r.checks.forEach((c) => row.rules.add(c));
      m.set(id, row);
    }
    return [...m.values()].sort((a, b) => b.rows - a.rows);
  }, [personRows]);

  // The proposals table: every auto-clean row is picked until the user changes the pick; held rows (held_until, kept by
  // the server) stay out of the apply.
  const rowId = (r: WorkRow) => `${r.record_key}|${r.top_field ?? ""}`;
  const held = useMemo(() => autoRows.filter((r) => !!r.held_until), [autoRows]);
  const open = useMemo(() => autoRows.filter((r) => !r.held_until), [autoRows]);
  const chosen = useMemo(() => (picked === null ? open : open.filter((r) => picked.includes(rowId(r)))), [picked, open]);
  const chosenRules = useMemo(() => {
    const auto = new Set(autoGroups.map((g) => g.check_id));
    return [...new Set(chosen.flatMap((r) => r.checks).filter((c) => auto.has(c)))];
  }, [chosen, autoGroups]);
  const next = (o.run?.run_number ?? o.heads.length) + 1;
  const sim = useSimulation(chosenRules.length && o.runId ? { module: o.module, run_id: o.runId, ...(o.systemId ? { system_id: o.systemId } : {}), rules: chosenRules } : null);
  const projected = sim.data?.after.score ?? null;

  const reminder = (w: Owner) => t("Draft a reminder to {owner}", { owner: w.name });
  useAletheiaScope({
    key: `${system}/${module}/clean`,
    label: t("Asking about {object}", { object: o.label }),
    suggestions: owners.map(reminder),
    context: { module: o.module, ...(o.runId ? { version_id: o.runId } : {}) },
    answer: (prompt): AletheiaAnswer | null => {
      const w = owners.find((x) => reminder(x) === prompt);
      if (!w) return null;
      // A draft only: Meridian sends no mail from here. Every number is the ledger's own.
      return {
        text: t("Draft for {owner}: {object} has {n} records waiting for you in the cleaning workbook, across {r} rules. Please fill the fix columns and send the workbook back so it can be imported. Meridian does not send this mail; copy it into your own mail.", { owner: w.name, object: o.label, n: int(w.rows), r: int(w.rules.size) }),
        evidence: [t("{n} records", { n: int(w.rows) }), ...[...w.rules].slice(0, 4)],
        actions: [],
      };
    },
  });

  if (d.loading) return <div aria-busy="true"><HeroSkeleton label={t("Loading the object")} /><Skeleton lines={6} label={t("Loading the fixes")} /></div>;
  if (d.error) return <ErrorState heading={t("The object could not be loaded")} retryLabel={t("Try again")} onRetry={d.retry} />;

  const apply = async () => {
    setConfirm(false);
    setBusy(true);
    let done = 0;
    try {
      for (const g of autoGroups) { await postAcceptAll(g.check_id, o.runId ?? undefined); done += 1; }
      toast(t("Auto-clean applied to {n} rules", { n: done }), "good");
    } catch {
      toast(t("Auto-clean stopped after {n} of {m} rules. Try again.", { n: done, m: autoGroups.length }), "bad");
    } finally {
      setBusy(false);
      void qc.invalidateQueries({ queryKey: ["v2"] });
    }
  };

  const applyChosen = async () => {
    setBusy(true);
    try {
      const res = await postDecide(chosen.map((r) => ({ module: r.module, record_key: r.record_key, check_id: r.checks[0], action: "accept" as const })), o.runId ?? undefined);
      toast(t("Applied {n} fixes", { n: res.updated }), "good");
    } catch {
      toast(t("The fixes could not be applied. Try again."), "bad");
    } finally {
      setBusy(false);
      void qc.invalidateQueries({ queryKey: ["v2"] });
    }
  };

  // Hold and release are kept by the server (POST /work/decide), so a held fix stays held on the next visit.
  const setHold = async (list: WorkRow[], action: "hold" | "release") => {
    setBusy(true);
    try {
      const res = await postDecide(list.map((r) => ({ module: r.module, record_key: r.record_key, check_id: r.checks[0], action })), o.runId ?? undefined);
      toast(action === "hold" ? t("Held {n} fixes", { n: res.updated }) : t("Released {n} fixes", { n: res.updated }), "good");
      setPicked(null);
    } catch {
      toast(t("The hold could not be saved. Try again."), "bad");
    } finally {
      setBusy(false);
      void qc.invalidateQueries({ queryKey: ["v2"] });
    }
  };
  const holdChosen = () => void setHold(chosen, "hold");

  const failing = d.open;
  const headline = failing > 0
    ? t("Meridian can fix {a} of the {n} failing records itself. The other {p} need the business.", { a: int(d.proposed), n: int(failing), p: int(d.person) })
    : t("No record is failing in {object}, so there is nothing to fix.", { object: o.label });
  const lead = t("Step 3 of the clean cycle for {object}. Meridian fixes what a rule can decide. Everything else goes to the owners in Excel.", { object: o.label });
  const steps = BOARD_COLS.map((c) => ({ id: c, label: colName(c) }));
  const labels = { atRisk: t("At risk"), go: t("Go"), cap70: t("Cap at 70"), cap85: t("Cap at 85"), measured: (n: number) => t("Measured {n}", { n }), projected: (n: number) => t("Projected {n}", { n }) };
  const marks = d.now === null ? [] : [{ id: "object", label: o.label, shown: d.now, measured: null, projected }];
  const objectHref = href(`/o/${system}/${module}`);
  const cycle = pf.data?.objects.find((r) => r.version_id === o.runId)?.cycle ?? null;
  const draftName = t("{object} cleaning fixes", { object: o.label });
  const draftBatch = async () => {
    setDraft(false);
    if (!o.runId) return;
    setBusy(true);
    try {
      const r = await draftBatchFromCleaning(draftName, o.runId);
      await qc.invalidateQueries({ queryKey: ["v2"] });
      toast(t("Draft batch {id} holds {n} fixes.", { id: r.id, n: r.items }), "good");
    } catch (e) {
      toast(errorSentence(e, t("The batch could not be drafted. Try again.")), "bad");
    } finally { setBusy(false); }
  };
  const cycleLine = cycle ? [t("Cycle {n}", { n: cycle.number }), cycle.since ? t("since {date}", { date: formatDate(cycle.since, "date") }) : null, cycle.downloaded_at ? t("workbook downloaded {date}", { date: formatDate(cycle.downloaded_at, "date") }) : null, cycle.imported_at ? t("workbook imported {date}", { date: formatDate(cycle.imported_at, "date") }) : null].filter(Boolean).join(", ") : null;

  const reviewCols: Column<WorkRow>[] = [
    { key: "record", label: t("Record"), width: 160, value: (r) => r.record_key, render: (r) => <span className="mx-num">{r.record_key}</span> },
    { key: "field", label: t("Field"), width: 220, value: (r) => r.top_field ?? "", render: (r) => (r.top_field ? <FieldChip code={r.top_field} description={r.field_description ?? ""} /> : DASH) },
    { key: "before", label: t("Before"), value: (r) => r.current_value ?? "", render: (r) => valueText(r.current_value, r.current_label) },
    { key: "after", label: t("After"), value: (r) => machineValue(r) ?? "", render: (r) => valueText(machineValue(r), r.suggested_label) },
    { key: "basis", label: t("Basis"), value: (r) => r.suggestion?.source ?? "", render: (r) => (r.suggestion ? <>{sourceText(r.suggestion.source)}{r.suggestion.confidence ? <> <Badge tone={r.suggestion.confidence === "high" ? "go" : "watch"}>{r.suggestion.confidence === "high" ? t("High confidence") : t("Medium confidence")}</Badge></> : null}</> : <span className="mx-muted">{t("Not reported")}</span>) },
    { key: "why", label: t("Why"), value: (r) => r.suggestion?.why ?? r.top_message ?? "", render: (r) => r.suggestion?.why ?? r.top_message ?? DASH },
  ];
  const proposalCols = reviewCols.slice(0, 5);
  const ownerCols: Column<Owner>[] = [
    { key: "owner", label: t("Owner"), value: (w) => w.name, render: (w) => w.name },
    { key: "rows", label: t("Rows to fix"), align: "end", sort: (w) => w.rows, render: (w) => int(w.rows) },
    { key: "rules", label: t("Rules"), align: "end", sort: (w) => w.rules.size, render: (w) => int(w.rules.size) },
    {
      key: "act", label: t("Actions"), render: (w) => (
        <div className="mx-links">
          <ExportMenu label={t("Workbook")} summary={t("The fix workbook with the records held by {owner}.", { owner: w.name })} formats={[{ id: "xlsx", label: t("Excel workbook") }]}
            options={<ExportOptions o={xo} />} onExport={() => exportFixSheet({ module: o.module, assigned: w.id, ...xo.query })} />
          <Button variant="ghost" title={t("Ask Aletheia to draft a reminder mail to this owner.")} onClick={() => chat.ask(reminder(w))}>{t("Remind")}</Button>
        </div>
      ),
    },
  ];

  return (
    <>
      <PageHeader
        title={headline}
        context={o.label}
        lead={lead}
        meta={cycleLine ? [cycleLine] : undefined}
        crumbs={[{ label: t("Objects"), href: href("/o") }, { label: o.label, href: objectHref }, { label: t("Fix") }]}
        stepper={<Stepper label={t("Where this object is in the clean cycle")} current={BOARD_COLS.indexOf("fix")} steps={steps} />}
        actions={<><ObjectModeSwitch module={o.module} label={o.label} /><Button variant="ghost" href={href(`/work/clean/${moduleSlug(o.module)}`)} title={t("Pull, clean in Excel, upload and re-score this object, step by step")}>{t("Open the clean cycle")}</Button><Button variant="ghost" href={href(d.fixPath("proposed"))} title={t("Every open finding of this object, with filters and bulk actions")}>{t("Full fix screen")}</Button></>}
      />

      <div className="mx-split">
        <div className="mx-col">
          <Card title={t("Fixed by Meridian")} sub={t("Proposed by rule, value map or cleaning, before and after.")}>
            <Tabs idBase="clean" label={t("Fixes")} value={tab} onChange={setTab} items={[
              { id: "auto", label: t("Auto-clean"), badge: int(d.proposed) },
              { id: "excel", label: t("Needs Excel"), badge: int(d.person) },
            ]} />
            <TabPanel idBase="clean" value={tab}>
              {tab === "auto"
                ? autoGroups.length
                  ? <ul className="mx-list" data-testid="auto-list">{autoGroups.map((g) => <li key={g.check_id}><FieldChip code={g.check_id} description={g.message ?? undefined} /> <span className="mx-muted">{t("{n} records", { n: int(Math.min(g.proposed, g.open)) })}</span></li>)}</ul>
                  : <EmptyState heading={t("Nothing to auto-clean")} body={t("No rule proposes a value for this object in this run.")} />
                : personGroups.length
                  ? <ul className="mx-list" data-testid="excel-list">{personGroups.map((g) => <li key={g.check_id}><FieldChip code={g.check_id} description={g.message ?? undefined} /> <span className="mx-muted">{t("{n} records", { n: int(g.open - Math.min(g.proposed, g.open)) })}</span></li>)}</ul>
                  : <EmptyState heading={t("Nothing needs a person")} body={t("Every open record has a proposed value.")} />}
            </TabPanel>
            <div className="mx-links">
              <Button variant="primary" title={!o.runId ? t("Run a pull first, there is no run to clean.") : !autoGroups.length ? t("No fixes can be applied automatically.") : busy ? t("Working on it, wait for it to finish.") : t("Apply every automatic fix to this run.")} disabled={!autoGroups.length || busy || !o.runId} onClick={() => setConfirm(true)}>{t("Apply auto-clean")}</Button>
              <Button variant="secondary" title={!autoRows.length ? t("No automatic changes to review.") : t("See each change before you apply it.")} disabled={!autoRows.length} onClick={() => setReview(true)}>{t("Review changes first")}</Button>
            </div>
          </Card>

          <Card title={t("Projected DQS")} sub={t("Gates at 70 and 85")}>
            <p className="mx-hero-n" data-testid="clean-dqs">{d.now === null ? DASH : fmt(d.now)}{projected !== null ? <span className="mx-muted"> {t("to {n}", { n: fmt(projected) })}</span> : null}</p>
            <ScoreRuler marks={marks} labels={labels} ariaLabel={t("Current and projected score against the gates")} showName={false} />
            {projected === null
              ? <p className="mx-muted" data-testid="projection-gap">{sim.isLoading ? t("Working out the projected score.") : t("No projected score: the simulation returned none for this run.")}</p>
              : <p className="mx-muted">{t("Projected once the auto-clean of {n} rules applies.", { n: autoGroups.length })}</p>}
          </Card>
        </div>

        <div className="mx-col">
          <Card title={t("Who fixes what")} sub={t("Failing records by who can fix them.")}>
            {failing > 0
              ? <BarList label={t("Who fixes what")} max={failing} items={[
                { id: "auto", label: t("Meridian, by rule"), value: d.proposed, display: int(d.proposed), sev: "good" },
                { id: "person", label: t("The business, in Excel"), value: d.person, display: int(d.person), sev: "medium" },
              ]} />
              : <p className="mx-muted">{t("Nothing to split: no failing records.")}</p>}
          </Card>
          <AletheiaInline
            title={t("Aletheia")} scope={t("Scoped to {object}", { object: o.label })}
            question={owners[0] ? reminder(owners[0]) : null}
            answer={owners.length ? [t("{n} owners hold records that need a person. {o} holds the most, with {r} records.", { n: owners.length, o: owners[0].name, r: int(owners[0].rows) })] : []}
            empty={t("No owner holds records for this object.")}
            evidenceLabel={t("Evidence")}
            evidence={owners.slice(0, 3).map((w) => ({ id: w.id, label: `${w.name}: ${t("{n} records", { n: int(w.rows) })}` }))}
            actions={owners.slice(0, 2).map((w) => ({ id: w.id, label: reminder(w), title: t("Ask Aletheia to draft the reminder. Meridian sends no mail."), onClick: () => chat.ask(reminder(w)) }))}
            askLabel={t("Ask Aletheia")} askPlaceholder={t("Ask about this object")} askButton={t("Ask")}
            onAsk={(q) => void chat.ask(q)}
          />
        </div>
      </div>

      <div className="mx-split">
        <Card title={t("Fixes by country")} sub={t("Records the auto-clean can fix and records that need a person, per country.")}>
          {stack.isLoading ? <Skeleton lines={3} label={t("Loading the countries")} />
            : stack.data && stack.data.countries.length
              ? <StackBars label={t("Fixes by country")} autoLabel={t("Meridian, by rule")} manualLabel={t("The business, in Excel")}
                items={stack.data.countries.map((c) => ({ id: c.country, label: countryLabel(c.country), auto: c.auto, manual: c.manual }))} />
              : <EmptyState heading={t("No country split")} body={stack.data?.reason ?? t("The country split could not be loaded for this run.")} />}
        </Card>
        <Card title={t("Where Version {n} would land", { n: next })} sub={t("The projected score if the ticked fixes are applied.")}>
          <p className="mx-hero-n" data-testid="land-dqs">{d.now === null ? DASH : fmt(d.now)}{projected !== null && chosenRules.length ? <span className="mx-muted"> {t("to {n}", { n: fmt(projected) })}</span> : null}</p>
          <ScoreRuler marks={d.now === null ? [] : [{ id: "land", label: o.label, shown: d.now, measured: null, projected: chosenRules.length ? projected : null }]} labels={labels} ariaLabel={t("Current score and where the ticked fixes would land")} showName={false} />
          {chosenRules.length ? null : <p className="mx-muted" data-testid="land-gap">{t("Tick at least one fix to see where the next version would land.")}</p>}
        </Card>
      </div>

      <Card title={t("Proposed fixes")} sub={t("Tick the fixes to apply. Held fixes stay out until you bring them back.")}
        action={<div className="mx-links">
          <Button variant="secondary" disabled={!chosen.length || busy} title={t("Hold the ticked fixes out of this apply for 30 days. The hold is saved, so it stays on your next visit.")} onClick={holdChosen}>{t("Hold selected")}</Button>
          {held.length ? <Button variant="ghost" disabled={busy} title={t("Bring every held fix back into the table.")} onClick={() => void setHold(held, "release")}>{t("Restore held")}</Button> : null}
          <Button variant="primary" disabled={!chosen.length || busy || !o.runId} title={t("Accept the ticked values. They go into your draft fix batch for approval.")} onClick={() => void applyChosen()}>{t("Apply {n} fixes", { n: int(chosen.length) })}</Button>
        </div>}>
        {rows.isLoading ? <Skeleton lines={4} label={t("Loading the fixes")} />
          : open.length ? <DataTable columns={proposalCols} rows={open} rowKey={rowId} label={t("Proposed fixes")} height={360} selection="multi" selectedKeys={chosen.map(rowId)} onSelectedKeys={setPicked} />
            : <EmptyState heading={t("Nothing to apply")} body={held.length ? t("Every proposed fix is held.") : t("No rule proposes a value for this object in this run.")} />}
      </Card>

      <Card
        title={t("With the business in Excel")}
        sub={t("Records that need a person, by owner.")}
        action={<ExportMenu label={t("Cleaning workbook")} disabled={!d.download} tip={!d.download ? t("No run yet") : undefined} summary={d.download ? t("The cleaning workbook for this object in this run, every failing record with its fix columns.") : t("No run yet")}
          formats={[{ id: "xlsx", label: t("Excel workbook") }]} onExport={() => (d.download ? d.download() : Promise.reject(new Error(t("No run yet"))))} />}
      >
        {rows.isLoading ? <Skeleton lines={4} label={t("Loading the fixes")} />
          : owners.length ? <DataTable columns={ownerCols} rows={owners} rowKey={(w) => w.id} label={t("With the business in Excel")} height={280} />
            : <EmptyState heading={t("Nothing needs a person")} body={t("Every open record has a proposed value.")} />}
        <p className="mx-muted" data-testid="owner-gap">
          {t("Owners are the assignees in the ledger. The cycle line shows when a cleaned workbook came back; workbooks are per object, so return by country is not tracked.")}
          {rows.hasNextPage ? ` ${t("Counted from the first {n} records.", { n: int(all.length) })}` : ""}
        </p>
      </Card>

      <div className="mx-links">
        <Button variant="ghost" href={objectHref} title={t("Go back to the object page.")}>{t("Back: {object}", { object: o.label })}</Button>
        <Button variant="secondary" disabled={!o.runId || busy || !can("apply")} title={t("Put every approved fix of this run in one draft batch for approval. Nothing changes in SAP.")} onClick={() => setDraft(true)}>{t("Draft a batch from approved fixes")}</Button>
        <Button variant="primary" disabled={!o.runId} title={t("Import the cleaned workbooks the business sent back.")} onClick={() => sheet.open("upload", { run: o.runId, module: o.module })}>{t("Next: Import workbooks")}</Button>
      </div>
      <Confirm open={draft} title={t("Draft a batch from approved fixes?")} confirmLabel={t("Draft the batch")} cancelLabel={t("Cancel")} onConfirm={() => void draftBatch()} onCancel={() => setDraft(false)}>
        <p>{t("Every approved fix of this run that changes a value goes into a draft batch named {name}. It still needs approval before anything is sent.", { name: draftName })}</p>
      </Confirm>

      <Confirm open={confirm} title={t("Apply auto-clean?")} confirmLabel={t("Apply auto-clean")} cancelLabel={t("Cancel")} onConfirm={() => void apply()} onCancel={() => setConfirm(false)}>
        <p>{t("Meridian accepts every proposed value for {n} rules. The values go into your draft fix batch for approval.", { n: autoGroups.length })}</p>
      </Confirm>
      <Sheet open={review} onClose={() => setReview(false)} label={t("Changes the auto-clean makes")} closeLabel={t("Close")}>
        <DataTable columns={reviewCols} rows={autoRows} rowKey={(r) => `${r.record_key}|${r.top_field ?? ""}`} label={t("Changes the auto-clean makes")} height={480} />
      </Sheet>
    </>
  );
}

const sourceText = (s: "rule" | "value_map" | "cleaning"): string => (s === "rule" ? t("Rule") : s === "value_map" ? t("Value map") : t("Cleaning"));
