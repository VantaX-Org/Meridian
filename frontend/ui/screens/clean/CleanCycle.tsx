"use client";

/**
 * Clean cycle of one object (route /work/clean/[object]): pull, analyse, clean in Excel, upload, re-analyse, new score.
 * Every figure is read from an existing endpoint. Where none exists the section says so (see the PR gap list).
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { getOwners } from "@/lib/api/owners";
import { matchColumns, type MatchResponse } from "@/lib/api/upload";
import { createBatchFromCleaning, errorText } from "@/lib/api/remediation";
import { extractionDryRun } from "@/lib/api/v2/roles";
import { downloadCleaningWorkbook, uploadCleaned, uploadCleanedBatch, uploadFix, uploadRows, uploadSentence, type RejectedRow, type RoundTripBatchResult } from "@/lib/api/v2/roundtrip";
import { checkSentence, checkWorkbook, flagReason, validationOf, type UploadChecks } from "@/lib/api/v2/upload-checks";
import { useRunsInfinite } from "@/lib/api/next/runs";
import { isDenied } from "@/lib/v2/denied";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { isAnalysed } from "@/lib/v2/run-label";
import { refreshV2, useLandscape, useReceipt } from "@/lib/v2/queries";
import { moduleFromSlug, systemForModule } from "@/lib/v2/score";
import { useTopFixes } from "@/lib/v2/step9-queries";
import { useWorkGroups } from "@/lib/v2/work-queries";
import {
  AletheiaInline, Button, Card, Chip, DataTable, DeniedState, EmptyState, ErrorState, ExportMenu, FieldChip, FileDrop, ImportDialog,
  PageHeader, ScoreRing, Skeleton, Stepper, useAletheia, useToast,
} from "@/ui/kit";
import { useCrumbs } from "@/ui/screens/flow";
import { RejectedRows } from "@/ui/screens/work/RejectedRows";
import { day, fieldText } from "@/ui/screens/work/shared";
import { compactCount, score } from "@/ui/screens/object/format";
import "@/ui/screens/work/clean.css";

const GATE = 70;

export function CleanCycle({ object }: { object: string }) {
  useInterfaceLang();
  const fx = useFixture();
  const crumbs = useCrumbs();
  const toast = useToast();
  const chat = useAletheia();
  const qc = useQueryClient();
  const mod = moduleFromSlug(decodeURIComponent(object));

  const [importing, setImporting] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [chk, setChk] = useState<UploadChecks | null>(null);
  const [applied, setApplied] = useState(false);
  const [before, setBefore] = useState<number | null>(null);
  const [unmatched, setUnmatched] = useState<{ rows: RejectedRow[]; fix?: string }>({ rows: [] });
  const [mapping, setMapping] = useState<MatchResponse | null>(null);
  const [full, setFull] = useState(false);
  const [batch, setBatch] = useState<RoundTripBatchResult | null>(null);
  const [batching, setBatching] = useState(false);

  const landscape = useLandscape(null);
  const L = landscape.data;
  const obj = L?.objects.find((o) => o.module === mod);
  const system = L ? systemForModule(L.systems, L.cells, mod) : undefined;
  const cell = L?.cells.find((c) => c.module === mod && c.system_id === system?.id);
  const runs = useRunsInfinite(system?.id ?? null, mod);
  const heads = runs.data?.pages.flatMap((p) => p.versions) ?? [];
  const head = heads.find((h) => isAnalysed(h.status)) ?? heads[0] ?? null;
  const receipt = useReceipt(mod, head?.id ?? null, !!head).data;
  const groups = useWorkGroups({ module: mod }, !!obj).data?.groups ?? [];
  const top = useTopFixes(mod, system?.id ?? null, head?.id ?? null, !!head).data;
  const owner = useQuery({ queryKey: ["v2", "clean-cycle-owner", fx], queryFn: () => getOwners("object"), staleTime: 60_000, retry: false })
    .data?.find((o) => o.ref === mod);

  const shown = receipt?.score ?? cell?.score ?? null;
  const proposed = groups.filter((g) => g.proposed > 0).sort((a, b) => b.proposed - a.proposed);
  const proposedTotal = proposed.reduce((n, g) => n + g.proposed, 0);
  const records = receipt?.records_checked ?? cell?.records_checked ?? null;
  const ready = chk && chk.verdict !== "fail" ? chk.edits : 0;
  const rejected = chk?.flagged_total ?? chk?.flagged?.length ?? 0;
  const best = top?.rules.reduce<number | null>((m, r) => (r.after_score !== null && (m === null || r.after_score > m) ? r.after_score : m), null) ?? null;
  const step = !head ? 0 : applied ? 4 : chk ? 3 : 2;

  const dry = useMutation({ mutationFn: () => extractionDryRun(system!.id, [mod]), onError: (e) => toast(errorText(e), "bad") });
  const fixBatch = useMutation({
    mutationFn: () => createBatchFromCleaning(t("Clean cycle {object}", { object: obj?.label ?? mod }), { version_id: head!.id }),
    onSuccess: (b) => { toast(t("Fix batch created with {n} fixes.", { n: b.items }), "good"); refreshV2(qc); },
    onError: (e) => toast(errorText(e), "bad"),
  });

  // Climb: measured score of each run, oldest first, then the best single fix as the projection.
  const cycles = heads.slice(0, 5).reverse().map((h) => {
    const s = h.dqs_summary?.[mod];
    return { id: h.id, n: h.run_number ?? null, at: day(h.run_at), v: s?.raw_score ?? s?.composite_score ?? null };
  }).filter((c): c is typeof c & { v: number } => c.v !== null);

  const download = () => { if (!head) throw new Error(t("Pick a run and an object first")); return downloadCleaningWorkbook(head.id, mod); };
  const dlMenu = (label: string) => <ExportMenu label={label} disabled={!head} tip={!head ? t("No run yet") : undefined} formats={[{ id: "xlsx", label: t("Excel workbook") }]} onExport={download} />;

  const readMapping = async (f: File) => {
    setMapping(null);
    if (!/\.csv$/i.test(f.name)) return;
    const lines = (await f.text()).split(/\r?\n/).filter(Boolean).slice(0, 6).map((l) => l.split(","));
    if (lines.length) setMapping(await matchColumns(lines[0], lines.slice(1), f.name, mod).catch(() => null));
  };

  const sendMany = async (list: FileList | null) => {
    const files = list ? [...list].slice(0, 20) : [];
    if (!files.length || !head) return;
    setBatching(true);
    try {
      const r = await uploadCleanedBatch(files, head.id, mod, true);
      setBatch(r);
      toast(t("{ok} of {n} files applied.", { ok: r.succeeded, n: r.items.length }), r.succeeded ? "good" : "bad");
      refreshV2(qc);
    } catch (e) {
      toast(uploadSentence(e, t("The upload did not work. Nothing was changed.")), "bad");
    } finally { setBatching(false); }
  };

  if (landscape.isLoading || runs.isLoading) return <Skeleton lines={8} label={t("Loading the clean cycle")} />;
  if (isDenied(landscape.error) || isDenied(runs.error)) return <DeniedState />;
  if (landscape.isError) return <ErrorState heading={t("The clean cycle could not be loaded")} retryLabel={t("Try again")} onRetry={() => void landscape.refetch()} />;
  if (!obj) return <EmptyState heading={t("No object is licensed to clean")} body={t("Ask an administrator to license an object, then pull it.")} action={<Button href={withFixture("/o", fx)} title={t("Open the objects")}>{t("Open objects")}</Button>} />;

  const flagged = new Map<string, { description: string; reasons: Map<string, number> }>();
  for (const c of chk?.flagged ?? []) {
    const e = flagged.get(c.field) ?? { description: fieldText(c.field, c.description), reasons: new Map<string, number>() };
    e.reasons.set(c.reason, (e.reasons.get(c.reason) ?? 0) + 1);
    flagged.set(c.field, e);
  }
  const sheets = [
    { id: "1", name: t("Start here"), note: t("What to change, in plain steps, with one worked example"), records: null as number | null, cells: null as number | null },
    { id: "2", name: t("Fix list"), note: t("One row per open finding: the rule and its description, the value now, a cell for the fix"), records, cells: proposedTotal + (receipt?.breaches.length ?? 0) },
    { id: "3", name: t("Allowed values"), note: t("Every code with its description, as a dropdown on the fix cell"), records: null, cells: null },
  ];

  return (
    <div className="mx-clean">
      <PageHeader crumbs={crumbs("work", t("Clean cycle")).slice(0, 2).concat([{ label: t("Clean cycle") }, { label: obj.label }])}
        title={t("Clean cycle")}
        context={head ? t("Run {n}, pulled {date}", { n: head.run_number ?? "", date: day(head.run_at) }) : t("No run yet")}
        actions={<>
          <Button variant="primary" disabled={!head} title={head ? t("Upload the workbook you cleaned in Excel") : t("Pull the object first")} onClick={() => setImporting(true)}>{t("Upload cleaned workbook")}</Button>
          {dlMenu(t("Export workbook"))}
          <Button href={withFixture(`/runs?object=${encodeURIComponent(mod)}`, fx)} title={t("Every run of this object")}>{t("Cycle history")}</Button>
        </>}
        stepper={<Stepper label={t("Clean cycle steps")} current={step} steps={[
          { id: "pull", label: t("Pull") }, { id: "analyse", label: t("Analyse") }, { id: "excel", label: t("Clean in Excel") },
          { id: "upload", label: t("Upload"), state: chk?.verdict === "fail" ? "error" : undefined, hint: chk?.verdict === "fail" ? t("{n} checks failed. Fix the file in Excel and upload it again.", { n: chk.checks.filter((c) => c.status === "fail").length }) : undefined },
          { id: "reanalyse", label: t("Re-analyse") }, { id: "score", label: t("New score") },
        ]} />} />

      <Card title={t("Score climb")} sub={cycles.length ? t("Measured score per cycle, gate at {g}", { g: GATE }) : undefined}>
        {cycles.length < 2 && best === null ? <EmptyState heading={t("Not enough cycles yet")} body={t("The climb appears after the second run of this object.")} /> : (
          <>
            {cycles.map((c) => (
              <div key={c.id} className="mx-clean-cycle">
                <span>{t("Cycle {n}", { n: c.n ?? "" })}</span>
                <span className="mx-clean-track" role="img" aria-label={score(c.v)}><span style={{ width: `${Math.min(100, c.v)}%` }} /><i style={{ insetInlineStart: `${GATE}%` }} /></span>
                <span><b>{score(c.v)}</b> <span className="mx-muted">{c.at}</span></span>
              </div>
            ))}
            {best !== null ? (
              <div className="mx-clean-cycle">
                <span>{t("Projected")}</span>
                <span className="mx-clean-track" role="img" aria-label={score(best)}><span style={{ width: `${Math.min(100, best)}%` }} /><i style={{ insetInlineStart: `${GATE}%` }} /></span>
                <span><b>{score(best)}</b> <span className="mx-muted">{t("if the best open fix is applied")}</span></span>
              </div>
            ) : null}
          </>
        )}
      </Card>

      <AletheiaInline variant="strip" title={t("Aletheia")} scope={t("Scoped to {object}", { object: obj.label })}
        question={null}
        answer={best !== null && shown !== null ? [t("Fixing {rule} alone lifts {object} from {a} to {b}.", { rule: top?.rules.find((r) => r.after_score === best)?.check_id ?? "", object: obj.label, a: score(shown), b: score(best) })] : []}
        empty={t("No projection for this run yet.")}
        evidenceLabel={t("Evidence")}
        evidence={(top?.rules ?? []).slice(0, 2).map((r, i) => ({ id: r.check_id, label: `E${i + 1} ${r.check_id}: ${r.failing}` }))}
        actions={[
          { id: "prefill", label: t("Prefill the rest"), title: t("Open the fix proposals, each already filled in with its basis"), href: withFixture("/work/proposals", fx) },
          { id: "why", label: t("Why {n}", { n: best !== null ? score(best) : "" }), title: t("Ask Aletheia where the projected score comes from"), onClick: () => void chat.ask(t("Why would {object} reach {n}?", { object: obj.label, n: best !== null ? score(best) : "" })) },
        ]}
        askLabel={t("Ask Aletheia")} askPlaceholder={t("Ask about this cycle")} askButton={t("Ask")} onAsk={(q) => void chat.ask(q)} />

      <div className="mx-clean-pair">
        <Card title={t("1 Pull")} sub={system ? system.name : undefined}>
          <div className="mx-chips" role="group" aria-label={t("Pull scope")}>
            <Chip selected={!full} onClick={() => setFull(false)}>{t("Changes only")}</Chip>
            <Chip selected={full} onClick={() => setFull(true)}>{t("Full pull")}</Chip>
          </div>
          <p className="mx-clean-sub">{head ? t("{n} records from {system}, run {run}.", { n: records === null ? "-" : compactCount(records), system: system?.name ?? "", run: head.run_number ?? "" }) : t("No run yet")}</p>
          {dry.data ? (
            <p className="mx-clean-sub">{t("A dry run reads {n} rows from {tables} tables in about {s} seconds.", { n: compactCount(dry.data.total_rows), tables: dry.data.tables.length, s: Math.round(dry.data.seconds) })}{" "}
              {dry.data.delta.available ? t("Changes since {d} are available.", { d: day(dry.data.delta.since) }) : t("Changes only is not available: {r}", { r: dry.data.delta.reason })}</p>
          ) : null}
          <div className="mx-links">
            <Button disabled={!system || dry.isPending} title={t("Count what the pull would read. Nothing is read or changed.")} onClick={() => dry.mutate()}>{dry.isPending ? t("Counting") : t("Dry run")}</Button>
            <Button href={withFixture("/load", fx)} title={t("Open the loads screen to start the pull")}>{t("Start pull")}</Button>
          </div>
        </Card>

        <Card title={t("3 Clean in Excel")} sub={t("{n} sheets", { n: sheets.length })}>
          <DataTable label={t("Sheets in the workbook")} rows={sheets} rowKey={(s) => s.id}
            columns={[
              { key: "name", label: t("Sheet"), render: (s) => <><span className="mx-code">{s.id}</span> <b>{s.name}</b><div className="mx-muted">{s.note}</div></> },
              { key: "records", label: t("Records"), align: "end", render: (s) => (s.records === null ? "-" : compactCount(s.records)) },
              { key: "cells", label: t("Cells to fix"), align: "end", render: (s) => (s.cells === null ? "-" : compactCount(s.cells)) },
              { key: "pre", label: t("Prefilled"), align: "end", render: (s) => (s.id === "2" ? compactCount(proposedTotal) : "-") },
            ]} />
          <div className="mx-links">{dlMenu(t("Export workbook"))}
            <Button href={withFixture("/work?open=export", fx)} title={t("Export the workbooks of several objects at once")}>{t("Export for several objects")}</Button></div>
        </Card>
      </div>

      <Card title={t("4 Upload")} sub={file ? file.name : t("No file yet")}>
        <FileDrop accept=".xlsx,.csv" label={t("Choose the cleaned file")} status={file ? file.name : t("Drop the Excel file you cleaned.")}
          onFile={(f) => { if (f) { setFile(f); setImporting(true); void readMapping(f); } }} />
        {batching ? <p className="mx-clean-sub" role="status">{t("Uploading. The files are applied one at a time.")}</p> : null}
        {batch ? (
          <ul className="mx-clean-why" aria-label={t("Batch upload results")}>
            {batch.items.map((i) => <li key={i.file_name}>{i.file_name}: {i.ok ? t("{n} rows applied", { n: i.result?.applied ?? 0 }) : i.error ?? t("Not applied")}</li>)}
          </ul>
        ) : null}
        {!chk ? <EmptyState heading={t("No upload to check yet")} body={t("Download the workbook, type the fixes in Excel, then choose the saved file here.")} /> : (
          <>
            <DataTable label={t("Match check")} rows={chk.checks} rowKey={(c) => c.id}
              columns={[
                { key: "c", label: t("Check"), render: (c) => checkSentence(c.id) },
                { key: "s", label: t("Result"), render: (c) => c.status === "pass" ? t("Passed") : c.status === "warn" ? t("Warning") : t("Failed") },
              ]} />
            {mapping ? (
              <DataTable label={t("Column match")} rows={mapping.mappings} rowKey={(m) => m.source_column}
                columns={[
                  { key: "src", label: t("Your column"), render: (m) => m.source_column },
                  { key: "to", label: t("Matched to"), render: (m) => (m.target_field ? <FieldChip code={m.target_field} description={fieldText(m.target_field)} /> : t("No match")) },
                  { key: "cf", label: t("Confidence"), align: "end", render: (m) => `${Math.round(m.confidence * 100)}%` },
                ]} />
            ) : null}
            <h3 className="mx-clean-sub">{t("What the upload changes")}</h3>
            <ul className="mx-tiles" aria-label={t("Upload counts")}>
              <li><b>{ready}</b> {t("Ready to apply")}</li>
              <li><b>{rejected}</b> {t("Needs review")}</li>
            </ul>
            {flagged.size ? (
              <ul className="mx-clean-why">
                {[...flagged].map(([code, e]) => (
                  <li key={code}><FieldChip code={code} description={e.description} /> {[...e.reasons].map(([r, n]) => `${flagReason(r)} (${n})`).join(", ")}</li>
                ))}
              </ul>
            ) : null}
            <div className="mx-links">
              {rejected ? dlMenu(t("Download {n} to fix", { n: compactCount(rejected) })) : null}
              <Button disabled={!head || fixBatch.isPending} title={t("Turn the cleaning proposals of this run into a fix batch for the stewards")} onClick={() => fixBatch.mutate()}>{t("Send as fix batch")}</Button>
            </div>
          </>
        )}
        <RejectedRows rows={unmatched.rows} fix={unmatched.fix} />
        <div className="mx-links">
          <label className="mx-clean-sub">{t("Upload several files")}{" "}
            <input type="file" multiple accept=".xlsx,.csv" disabled={!head || batching} aria-label={t("Cleaned files")}
              title={t("Upload up to 20 cleaned workbooks at once. Each file is applied on its own; one bad file does not stop the others.")}
              onChange={(e) => { void sendMany(e.target.files); e.target.value = ""; }} /></label>
        </div>
      </Card>

      <Card title={t("6 New score")} sub={obj.label}>
        <div className="mx-row">
          <figure><ScoreRing value={applied ? before : shown} label={t("Now")} naLabel={t("No score")} size={96} /><figcaption>{t("Now")}</figcaption></figure>
          <figure><ScoreRing value={applied ? shown : null} label={t("After upload")} naLabel={t("Upload to see")} size={96} /><figcaption>{t("After upload")}</figcaption></figure>
          <figure><ScoreRing value={best} label={t("After the best open fix")} naLabel={t("No projection")} size={96} /><figcaption>{t("After the best open fix")}</figcaption></figure>
        </div>
        {owner?.owner_name ? <Button href={withFixture("/approvals?view=stewardship", fx)} title={t("Open the stewardship screen to ask the owner")}>{t("Ask {name}", { name: owner.owner_name })}</Button> : null}
      </Card>

      <ImportDialog open={importing} onClose={() => setImporting(false)} label={t("Upload the cleaned file")} closeLabel={t("Close")}
        accept=".xlsx" fileLabel={t("Choose the cleaned file")} hint={t("Drop the Excel file you cleaned.")} target={t("PROD")}
        validate={async (f) => {
          if (!head) throw new Error(t("Pick a run and an object first"));
          setFile(f); setApplied(false); setUnmatched({ rows: [] });
          const r = await checkWorkbook(f, head.id, mod);
          setChk(r);
          return validationOf(r);
        }}
        apply={async (f, v) => {
          if (!head) throw new Error(t("Pick a run and an object first"));
          let r;
          try { r = await uploadCleaned(f, head.id, mod, true, (v?.rejected ?? 0) > 0); }
          catch (e) {
            setUnmatched({ rows: uploadRows(e), fix: uploadFix(e) });
            throw new Error(uploadSentence(e, t("The upload did not work. Nothing was changed.")));
          }
          setBefore(shown);
          setUnmatched({ rows: r.unmatched_rows ?? [] });
          setApplied(true);
          refreshV2(qc);
          return t("{n} rows applied. Rescoring.", { n: r.applied });
        }} />
    </div>
  );
}
