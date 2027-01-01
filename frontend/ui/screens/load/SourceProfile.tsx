"use client";

import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { formatInt } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { useFixture } from "@/lib/api/v2/fixture";
import { errorSentence } from "@/lib/api/v2/client";
import { getSystemsExtended } from "@/lib/api/v2/runs";
import {
  dryRunSource, getMappingPack, getMappingPacks, sniffSource,
  type ProfileReport, type SourceDryRun, type SourceProfile as Profile,
} from "@/lib/api/v2/migration";
import { Badge, Button, Card, DataTable, EmptyState, ErrorState, Field, FieldChip, FileDrop, Input, Select, Skeleton, StatTile, Toggle } from "@/ui/kit";

const ACCEPT = ".csv,.tsv,.txt,.dat,.xlsx,.xlsm,.xls,.ods,.db,.sqlite,.sqlite3";
const DATE_FORMATS = ["%d.%m.%Y", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d", "%Y.%m.%d", "%d.%m.%y", "%d/%m/%y"];

/** The columns a pack reads from one source table: the plain column names of its maps from that table. */
export function packColumns(body: Record<string, unknown> | undefined, table: string): string[] {
  const maps = (body?.maps ?? []) as { from?: string; fields?: Record<string, unknown> }[];
  const out = new Set<string>();
  for (const m of maps) {
    if (m.from !== table) continue;
    for (const v of Object.values(m.fields ?? {})) if (typeof v === "string") out.add(v);
  }
  return [...out].sort();
}

/** A source that is not SAP: an HR or payroll export, a workbook or a SQLite database, read under a profile the
 * user checks (delimiter, encoding, header row, date format, which of its columns is which), then dry-run through
 * a mapping pack against a SuccessFactors destination. Nothing is kept and nothing is sent. */
export function SourceProfile() {
  const fx = useFixture();
  const sys = useQuery({ queryKey: ["v2", "systems", fx], queryFn: getSystemsExtended, staleTime: 30000 });
  const packs = useQuery({ queryKey: ["ui", "load", fx, "mapping-packs"], queryFn: getMappingPacks, staleTime: 60000 });
  const dests = (sys.data ?? []).filter((s) => s.system_type === "successfactors");
  const filePacks = (packs.data?.packs ?? []).filter((p) => p.source_type === "file");
  const [file, setFile] = useState<File | null>(null);
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [reports, setReports] = useState<ProfileReport[]>([]);
  const [pack, setPack] = useState("");
  const [dest, setDest] = useState("");
  const chosenPack = pack || filePacks.find((p) => p.pack === "generic_hr_csv")?.pack || filePacks[0]?.pack || "";
  const chosenDest = dest || dests[0]?.id || "";
  const body = useQuery({ queryKey: ["ui", "load", fx, "mapping-pack", chosenPack], queryFn: () => getMappingPack(chosenPack), enabled: !!chosenPack, staleTime: 60000 });
  const sniff = useMutation({
    mutationFn: (f: File) => sniffSource(f),
    onSuccess: (r) => { setProfiles(r.tables.map((x) => ({ ...x.profile, table: x.profile.table }))); setReports(r.tables.map((x) => x.report)); },
  });
  const run = useMutation({ mutationFn: () => dryRunSource(file as File, { pack: chosenPack, target_system_id: chosenDest, profiles }) });
  const pick = (f: File | null) => { setFile(f); setProfiles([]); setReports([]); run.reset(); if (f) sniff.mutate(f); };
  const edit = (i: number, patch: Partial<Profile>) => { setProfiles(profiles.map((p, j) => (j === i ? { ...p, ...patch } : p))); run.reset(); };

  return (
    <Card title={t("Bring in a source that is not SAP")} sub={t("An HR or payroll export, a workbook or a SQLite database, read the way you check below")}>
      <FileDrop accept={ACCEPT} onFile={pick} label={t("Choose the export or database file")}
        status={file ? t("{name}, {kb} KB", { name: file.name, kb: formatInt(Math.ceil(file.size / 1024)) }) : t("CSV, TSV, Excel, OpenDocument or SQLite, up to 25 MB. The file is read, not kept.")} />
      {sniff.isPending ? <Skeleton lines={4} label={t("Reading the file")} /> : null}
      {sniff.isError ? <ErrorState heading={t("The file could not be read")} body={errorSentence(sniff.error, t("Check the file and try again."))} retryLabel={t("Retry")} onRetry={() => file && sniff.mutate(file)} /> : null}
      {sniff.isSuccess && !profiles.length ? <EmptyState heading={t("The file holds no table to read")} body={t("Check that the file has a header row and at least one row of data.")} /> : null}
      {profiles.map((p, i) => (
        <ProfileForm key={`${p.sheet ?? ""}${p.source_table ?? ""}${i}`} profile={p} report={reports[i]} columns={packColumns(body.data?.body, p.table)}
          packLoading={body.isLoading} onChange={(patch) => edit(i, patch)} />
      ))}
      {profiles.length ? (
        <>
          <div className="mx-links">
            <Field label={t("Mapping pack")}>
              <Select value={chosenPack} onChange={(e) => { setPack(e.target.value); run.reset(); }} disabled={packs.isError || !filePacks.length}
                options={filePacks.map((x) => ({ value: x.pack, label: x.title || x.pack }))} />
            </Field>
            <Field label={t("Destination")}>
              <Select value={chosenDest} onChange={(e) => { setDest(e.target.value); run.reset(); }} disabled={!dests.length}
                options={dests.map((s) => ({ value: s.id, label: s.name }))} />
            </Field>
            <Button variant="primary" onClick={() => run.mutate()} disabled={!file || !chosenPack || !chosenDest || run.isPending}
              title={!chosenDest ? t("Connect the SuccessFactors system the data goes to first.") : run.isPending ? t("Reading the destination and checking every record.") : t("Nothing is sent to the destination.")}>
              {run.isPending ? t("Working…") : t("Dry run")}
            </Button>
          </div>
          {!dests.length && !sys.isLoading ? <p className="mx-muted">{t("No SuccessFactors destination yet. Connect the system the data goes to; the dry run checks against its own metadata.")}</p> : null}
          {packs.isError ? <p className="mx-muted">{t("The mapping packs could not be loaded.")}</p> : null}
        </>
      ) : null}
      {run.isError ? <ErrorState heading={t("The dry run did not finish")} body={errorSentence(run.error, t("Check the file and try again."))} retryLabel={t("Retry")} onRetry={() => run.mutate()} /> : null}
      {run.data ? <DryRunResult r={run.data} /> : null}
    </Card>
  );
}

function ProfileForm({ profile: p, report, columns, packLoading, onChange }: {
  profile: Profile; report?: ProfileReport; columns: string[]; packLoading: boolean; onChange: (patch: Partial<Profile>) => void;
}) {
  const file = p.kind === "file";
  const heads = report?.columns ?? [];
  const mapped = Object.keys(p.columns).length;
  return (
    <section aria-label={t("Profile of {table}", { table: p.source_table || p.sheet || p.table })}>
      <h3 className="mx-card-t">{p.source_table || p.sheet || p.table}</h3>
      <p className="mx-muted">
        {t("{rows} rows, {cols} columns.", { rows: formatInt(report?.rows ?? 0), cols: formatInt(heads.length) })}{" "}
        {report?.date_cells_unparsed ? t("{n} dates do not match the date format.", { n: formatInt(report.date_cells_unparsed) }) : null}
      </p>
      {report?.ambiguous_formats?.length ? (
        <p role="status"><Badge tone="watch">{t("Check the date format")}</Badge> {t("Every date also reads as {alt}. Pick the one the export uses.", { alt: report.ambiguous_formats.join(", ") })}</p>
      ) : null}
      <div className="mx-links">
        <Field label={t("Feeds the pack table")}><Input value={p.table} onChange={(e) => onChange({ table: e.target.value })} /></Field>
        {file ? (
          <>
            <Field label={t("Header row")}><Input type="number" min={1} value={p.header_row ?? 1} onChange={(e) => onChange({ header_row: Math.max(1, Number(e.target.value) || 1) })} /></Field>
            <Field label={t("Delimiter")} hint={p.delimiter === "\t" ? t("Tab") : undefined}><Input value={p.delimiter ?? ""} maxLength={1} onChange={(e) => onChange({ delimiter: e.target.value || null })} /></Field>
            <Field label={t("Encoding")}><Input value={p.encoding ?? ""} onChange={(e) => onChange({ encoding: e.target.value || null })} /></Field>
          </>
        ) : null}
        <Field label={t("Date format")}>
          <Select value={p.date_format ?? ""} onChange={(e) => onChange({ date_format: e.target.value || null })}
            options={[{ value: "", label: t("ISO or SAP dates only") }, ...DATE_FORMATS.map((f) => ({ value: f, label: f }))]} />
        </Field>
        <Toggle label={t("Decimal comma (0,8)")} checked={p.decimal === ","} onChange={(v) => onChange({ decimal: v ? "," : null })} />
      </div>
      {heads.length ? (
        <DataTable<string>
          label={t("Which column is which")}
          rows={heads}
          rowKey={(h) => h}
          columns={[
            { key: "h", label: t("Column in the source"), sort: (h) => h, render: (h) => <FieldChip code={h} description={p.date_columns.includes(h) ? t("Date, in the date format") : undefined} /> },
            { key: "d", label: t("Date"), render: (h) => (
              <Toggle hideLabel label={t("{col} holds dates", { col: h })} checked={p.date_columns.includes(h)}
                onChange={(v) => onChange({ date_columns: v ? [...p.date_columns, h] : p.date_columns.filter((c) => c !== h) })} />
            ) },
            { key: "m", label: t("Pack column"), render: (h) => (
              <Select aria-label={t("Pack column for {col}", { col: h })} value={p.columns[h] ?? ""} disabled={packLoading}
                onChange={(e) => { const next = { ...p.columns }; if (e.target.value) next[h] = e.target.value; else delete next[h]; onChange({ columns: next }); }}
                options={[{ value: "", label: t("Keep its own name") }, ...columns.map((c) => ({ value: c, label: c }))]} />
            ) },
          ]}
        />
      ) : null}
      <p className="mx-muted">{t("{n} of {m} columns renamed to the pack's names.", { n: formatInt(mapped), m: formatInt(heads.length) })}</p>
    </section>
  );
}

function DryRunResult({ r }: { r: SourceDryRun }) {
  const ents = Object.entries(r.entities).map(([entity, e]) => ({ entity, ...e }));
  const records = ents.reduce((a, e) => a + e.records, 0);
  const failed = ents.reduce((a, e) => a + e.failed, 0);
  const reasons = Object.entries(r.errors_by_reason).map(([reason, n]) => ({ reason, n }));
  return (
    <section aria-label={t("Dry run result")}>
      <p role="status">
        {r.clean ? <Badge tone="go">{t("Clean")}</Badge> : <Badge tone="stop">{t("Not clean")}</Badge>}{" "}
        {r.clean ? t("Every record passes the destination's checks. Nothing was sent.") : t("Some records would be refused. Fix the source or the profile and run it again.")}
      </p>
      <dl className="mx-tiles">
        <StatTile label={t("Records")} value={formatInt(records)} note={t("{n} objects of the destination", { n: formatInt(ents.length) })} />
        <StatTile label={t("Would be refused")} value={formatInt(failed)} note={t("Records with an error")} />
        <StatTile label={t("Pack errors")} value={formatInt(r.validation.counts.errors ?? 0)} note={t("{n} warnings", { n: formatInt(r.validation.counts.warnings ?? 0) })} />
      </dl>
      {ents.length ? (
        <DataTable
          label={t("Records per object")}
          rows={ents}
          rowKey={(e) => e.entity}
          columns={[
            { key: "entity", label: t("Object"), sort: (e) => e.entity, render: (e) => <FieldChip code={e.entity} /> },
            { key: "records", label: t("Records"), align: "end", sort: (e) => e.records, render: (e) => formatInt(e.records) },
            { key: "failed", label: t("Would be refused"), align: "end", sort: (e) => e.failed, render: (e) => formatInt(e.failed) },
            { key: "warnings", label: t("Warnings"), align: "end", sort: (e) => e.warnings, render: (e) => formatInt(e.warnings) },
          ]}
        />
      ) : <EmptyState heading={t("No record reached the destination's shape")} body={t("Rename the source columns to the pack's names, then run it again.")} />}
      {reasons.length ? (
        <DataTable
          label={t("Why records would be refused")}
          rows={reasons}
          rowKey={(x) => x.reason}
          columns={[
            { key: "reason", label: t("Reason"), render: (x) => x.reason },
            { key: "n", label: t("Records"), align: "end", sort: (x) => x.n, render: (x) => formatInt(x.n) },
          ]}
        />
      ) : null}
      {r.validation.errors.length ? (
        <ul aria-label={t("Pack errors")}>{r.validation.errors.map((e) => <li key={`${e.where}${e.name}`}><FieldChip code={e.name} description={e.message} /></li>)}</ul>
      ) : null}
      <p className="mx-muted">{t("Not checked here: {list}.", { list: r.not_run.join("; ") })}</p>
    </section>
  );
}
