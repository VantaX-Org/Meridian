"use client";

import { useId, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { fixtureActive, useFixture, withFixture } from "@/lib/api/v2/fixture";
import { t } from "@/lib/v2/i18n";
import { moduleText } from "@/lib/v2/labels";
import { getSystemsExtended } from "@/lib/api/v2/runs";
import { getSystemObjects } from "@/lib/api/system-objects";
import { startRun, useRunsPage } from "@/lib/api/next/runs";
import { FIXTURE_MODULES } from "@/lib/api/next/runs-fixture";
import { checkCleaned, checksOf, matchFileColumns, needsParent, uploadCleaned, uploadFix, uploadRows, uploadSentence, type RejectedRow } from "@/lib/api/v2/roundtrip";
import { RejectedRows } from "@/ui/screens/work/RejectedRows";
import { describeField } from "@/lib/v2/sap-fields";
import type { ColumnMapping } from "@/lib/api/upload";
import { validationOf } from "@/lib/api/v2/upload-checks";
import { getRunExtractTarget, openExtractTargetFile, refillExtractTarget } from "@/lib/api/v2/extract-target";
import { formatDate } from "@/lib/format";
import { Button, Chip, DataTable, EmptyState, ErrorState, Field, FieldChip, Select, Skeleton, Toggle, useSheet, useToast, type Column, type SheetDef, ExportMenu, ImportSheet } from "@/ui/kit";
import { getLedgerHead } from "@/lib/api/v2/ledger";
import { getSnapshotManifest, postReplay, type ReplayRules } from "@/lib/api/v2/replay";
import { errorSentence } from "@/lib/api/v2/client";
import { runPath, runTitle } from "./util";
import { PullMode, usePullMode } from "./PullMode";
import "./runs.css";


function Cycle() {
  const fx = useFixture();
  const router = useRouter();
  const toast = useToast();
  const sheet = useSheet();
  const systems = useQuery({ queryKey: ["next", "sheet", "systems", fx], queryFn: getSystemsExtended });
  const [sys, setSys] = useState("");
  const system = sys || systems.data?.[0]?.id || "";
  const objs = useQuery({
    queryKey: ["next", "sheet", "objects", system, fx],
    queryFn: async () => (fixtureActive() ? [...FIXTURE_MODULES] : (await getSystemObjects(system)).objects.filter((o) => o.licensed !== false).map((o) => o.object)),
    enabled: !!system,
  });
  const [picked, setPicked] = useState<string[]>([]);
  const [analyse, setAnalyse] = useState(true);
  const [busy, setBusy] = useState(false);
  const pull = usePullMode(system, picked);
  const objsLabel = useId();
  const go = async () => {
    setBusy(true);
    try { await startRun(system, { objects: picked, scope: {}, analyse, delta: pull.delta }); toast(t("Run started"), "good"); sheet.close(); router.push(withFixture("/runs?view=jobs", fx)); }
    catch { toast(t("The run could not start."), "bad"); } finally { setBusy(false); }
  };
  if (systems.isLoading) return <Skeleton lines={4} label={t("Loading the systems")} />;
  if (!systems.data?.length) return <EmptyState heading={t("No system connected")} body={t("Connect a system first.")} action={<Button href={withFixture("/s/new", fx)}>{t("Connect a system")}</Button>} />;
  return (
    <div className="rn-stack">
      <Field label={t("System")}><Select value={system} onChange={(e) => { setSys(e.target.value); setPicked([]); }} options={systems.data.map((s) => ({ value: s.id, label: s.name }))} /></Field>
      <div className="mx-field">
        <span className="mx-field-l" id={objsLabel}>{t("Objects to pull")}</span>
        <div className="rn-filters" role="group" aria-labelledby={objsLabel}>{(objs.data ?? []).map((o) => <Chip key={o} selected={picked.includes(o)} onClick={() => setPicked((p) => (p.includes(o) ? p.filter((x) => x !== o) : [...p, o]))}>{moduleText(o)}</Chip>)}</div>
      </div>
      <PullMode pull={pull} />
      <Toggle label={t("Score the data when the pull ends")} checked={analyse} onChange={setAnalyse} />
      <Button disabled={!picked.length || busy} onClick={go} title={busy ? t("The pull is starting.") : !picked.length ? t("Pick at least one object first.") : pull.delta ? t("Pull only what changed since the last pull.") : t("Pull every record of the picked objects.")}>{t("Start the run")}</Button>
    </div>
  );
}

/** Column auto-match (POST /upload/match): which SAP field each column of the chosen file reads as. */
function ColumnMatch({ file, module }: { file: File; module?: string }) {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["next", "upload-match", fx, file.name, file.size, file.lastModified, module], queryFn: () => matchFileColumns(file, module) });
  if (q.isLoading) return <Skeleton lines={3} label={t("Matching the columns")} />;
  if (q.isError) return <p className="mx-muted">{t("The columns could not be matched. The upload still reads the columns it knows.")}</p>;
  const m = q.data;
  if (!m) return null;
  const kind = (c: ColumnMapping) => ({ exact: t("Exact name"), alias: t("Known alias"), short_name: t("Field name"), ai: t("Suggested") })[c.match_type] ?? t("Not matched");
  const cols: Column<ColumnMapping>[] = [
    { key: "s", label: t("Column in the file"), render: (c) => c.source_column },
    { key: "f", label: t("SAP field"), render: (c) => c.target_field ? <FieldChip code={c.target_field} description={describeField(c.target_field) ?? undefined} /> : t("Not matched") },
    { key: "k", label: t("How it matched"), render: (c) => c.target_field ? t("{kind}, {pct}%", { kind: kind(c), pct: Math.round(c.confidence * 100) }) : kind(c) },
    { key: "r", label: t("Required"), render: (c) => (c.is_required ? t("Yes") : "") },
  ];
  return (
    <section aria-label={t("Column match")} className="rn-stack">
      <h3>{t("Column match")}</h3>
      <p className="mx-muted">{t("The file reads as {object} ({pct}% sure). Matched {n} of {m} columns.", { object: m.module_label, pct: Math.round(m.module_confidence * 100), n: m.mappings.filter((c) => c.target_field).length, m: m.mappings.length })}</p>
      <DataTable id="upload-match" label={t("Column match")} rows={m.mappings} rowKey={(c) => c.source_column} columns={cols} />
      {m.unmapped_required.length ? (
        <p role="note">{t("Required fields with no column:")} {m.unmapped_required.map((f) => <FieldChip key={f} code={f} description={describeField(f) ?? undefined} />)}</p>
      ) : null}
    </section>
  );
}

function Upload({ arg }: { arg: unknown }) {
  const a = (arg ?? {}) as { run?: string; module?: string };
  const qc = useQueryClient();
  const sheet = useSheet();
  const fx = useFixture();
  const router = useRouter();
  const [unmatched, setUnmatched] = useState<{ rows: RejectedRow[]; fix?: string }>({ rows: [] });
  const [picked, setPicked] = useState<File | null>(null);
  return (
    <>
    <ImportSheet accept=".xlsx,.csv" fileLabel={t("Cleaned file")} hint={t("Drop the Excel file you cleaned.")} target={t("PROD")}
      onDirty={sheet.guard}
      validate={async (f) => {
        setPicked(f);
        try { return validationOf(await checkCleaned(f, a.run, a.module)); }
        catch (e) {
          const c = checksOf(e);
          if (c) return validationOf(c);
          throw new Error(needsParent(e) && !a.run ? t("The file does not say which run it came from. Open this sheet from a run.") : uploadSentence(e, t("The file could not be checked.")));
        }
      }}
      apply={async (f, v) => {
        setUnmatched({ rows: [] });
        let r;
        try { r = await uploadCleaned(f, a.run, a.module, (v?.warnings ?? 0) > 0); }
        catch (e) {
          setUnmatched({ rows: uploadRows(e), fix: uploadFix(e) });
          throw new Error(uploadSentence(e, t("The upload did not work. Nothing was changed.")));
        }
        qc.invalidateQueries({ queryKey: ["next"] });
        sheet.close();
        router.push(withFixture(runPath(r.version_id), fx));
        return t("Uploaded. {n} values changed.", { n: r.applied });
      }} />
    {picked ? <ColumnMatch file={picked} module={a.module} /> : null}
    <RejectedRows rows={unmatched.rows} fix={unmatched.fix} />
    </>
  );
}

function Compare({ arg }: { arg: unknown }) {
  const a = ((arg ?? {}) as { run?: string }).run ?? "";
  const fx = useFixture();
  const router = useRouter();
  const sheet = useSheet();
  const runs = useRunsPage({ limit: 50 });
  const [b, setB] = useState("");
  const list = (runs.data?.versions ?? []).filter((r) => r.id !== a);
  const pick = b || list[0]?.id || "";
  if (runs.isLoading) return <Skeleton lines={3} label={t("Loading the runs")} />;
  if (!list.length) return <EmptyState heading={t("No other run to compare")} body={t("Pull the object again to get a second run.")} />;
  return (
    <div className="rn-stack">
      <Field label={t("Compare with")}><Select value={pick} onChange={(e) => setB(e.target.value)} options={list.map((r) => ({ value: r.id, label: runTitle(r) }))} /></Field>
      <Button onClick={() => { sheet.close(); router.push(withFixture(`${runPath(a)}/vs/${pick}`, fx)); }}>{t("Compare")}</Button>
    </div>
  );
}

function ExtractTarget({ arg }: { arg: unknown }) {
  const id = ((arg ?? {}) as { run?: string }).run ?? "";
  const fx = useFixture();
  const toast = useToast();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["next", "run", id, "extract-target", fx], queryFn: () => getRunExtractTarget(id), enabled: !!id });
  if (q.isLoading) return <Skeleton lines={4} label={t("Loading the target files")} />;
  const rows = q.data?.templates ?? [];
  if (!rows.length) return <EmptyState heading={t("No target files")} body={t("This run was not set up to fill a target template.")} />;
  const stat = (s: string) => ({ pending: t("Waiting"), filled: t("Filled"), failed: t("Failed"), skipped: t("Skipped") })[s] ?? s;
  const cols: Column<(typeof rows)[number]>[] = [
    { key: "m", label: t("Object"), render: (r) => moduleText(r.module) },
    { key: "t", label: t("Template"), render: (r) => r.template_name ?? r.template_id },
    { key: "s", label: t("Status"), render: (r) => stat(r.status) },
    { key: "e", label: t("Problem"), render: (r) => r.error ?? "" },
    { key: "a", label: t("Actions"), render: (r) => (
      <span className="rn-row-actions">
        {r.status === "filled" ? <ExportMenu label={t("Open file")} formats={[{ id: "xlsx", label: t("Excel workbook") }]} onExport={() => openExtractTargetFile(id, r.module)} /> : null}
        <Button variant="ghost" onClick={async () => { try { await refillExtractTarget(id, r.module); qc.invalidateQueries({ queryKey: ["next", "run", id, "extract-target"] }); toast(t("Filled again"), "good"); } catch { toast(t("It could not be filled again."), "bad"); } }}>{t("Fill again")}</Button>
      </span>
    ) },
  ];
  return <DataTable columns={cols} rows={rows} rowKey={(r) => r.module} label={t("Target files")} height={320} />;
}

/** Starts a replay of one run: which rules, which decisions, and the digest of the stored data it will read. */
function ReplayRun({ arg }: { arg: unknown }) {
  const id = ((arg ?? {}) as { run?: string }).run ?? "";
  const fx = useFixture();
  const toast = useToast();
  const qc = useQueryClient();
  const sheet = useSheet();
  const [rules, setRules] = useState<ReplayRules>("as_run");
  const [decisions, setDecisions] = useState<"run" | "now">("run");
  const [busy, setBusy] = useState(false);
  const man = useQuery({ queryKey: ["v2", "manifest", id, fx], queryFn: () => getSnapshotManifest(id), enabled: !!id, retry: false });
  if (man.isPending) return <Skeleton lines={4} label={t("Loading the stored data")} />;
  const missing = (man.error as { response?: { status?: number } } | null)?.response?.status === 404;
  if (missing) return <EmptyState heading={t("This run cannot be replayed")} body={t("It was stored before digests were kept, so there is nothing to prove the result against.")} />;
  if (man.isError || !man.data) return <ErrorState heading={t("The stored data could not be read")} retryLabel={t("Try again")} onRetry={() => void man.refetch()} />;
  const m = man.data;
  if (m.purged) return <EmptyState heading={t("This run cannot be replayed")} body={t("The data of this run was purged, so it cannot be replayed.")} />;
  const go = async () => {
    setBusy(true);
    try {
      const seq = decisions === "now" ? (await getLedgerHead()).last_seq : null;
      await postReplay({ version_id: id, rules, ledger_seq: seq, modules: null });
      void qc.invalidateQueries({ queryKey: ["v2", "replays", id] });
      toast(t("Replay started"), "good");
      sheet.close();
    } catch (e) { toast(errorSentence(e, t("The replay could not start.")), "bad"); } finally { setBusy(false); }
  };
  return (
    <div className="rn-stack">
      <h2 className="mx-card-t">{t("Replay this run")}</h2>
      <Field label={t("Rules")}><Select value={rules} onChange={(e) => setRules(e.target.value as ReplayRules)} options={[{ value: "as_run", label: t("As they were in this run") }, { value: "current", label: t("Today's rules") }]} /></Field>
      <Field label={t("Decisions")}><Select value={decisions} onChange={(e) => setDecisions(e.target.value as "run" | "now")} options={[{ value: "run", label: t("As they stood when the run finished") }, { value: "now", label: t("As they stand now") }]} /></Field>
      <p>{t("Stored data")} <code className="mx-code" title={m.manifest_sha256}>{m.manifest_sha256.slice(0, 12)}</code>{", "}{m.last_verified ? (m.last_verified.ok ? t("verified {date}, unchanged", { date: formatDate(m.last_verified.at, "date") }) : t("a stored table no longer matches its digest")) : t("not verified yet")}</p>
      {rules === "current" ? <p className="mx-muted" role="status">{t("Today's rules give a different result by design, so this replay cannot be byte for byte.")}</p> : null}
      <Button variant="primary" disabled={busy} onClick={() => void go()}>{t("Start the replay")}</Button>
    </div>
  );
}

export const RUN_SHEETS: Record<string, SheetDef> = {
  cycle: { label: t("Start a run"), render: () => <Cycle /> },
  upload: { label: t("Upload a cleaned file"), render: (arg) => <Upload arg={arg} /> },
  compare: { label: t("Compare runs"), render: (arg) => <Compare arg={arg} /> },
  "run-replay": { label: t("Replay this run"), render: (arg) => <ReplayRun arg={arg} /> },
  "extract-target": { label: t("Target files"), render: (arg) => <ExtractTarget arg={arg} /> },
};
