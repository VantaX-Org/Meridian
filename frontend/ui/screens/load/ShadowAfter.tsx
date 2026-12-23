"use client";

/** After the mock: the load log or reconciliation set against the prediction, what was missed, and what the system learned from it. */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatInt, formatPct } from "@/lib/format";
import { roleReason, useCan } from "@/lib/permissions";
import { errorSentence } from "@/lib/api/v2/client";
import { useFixture } from "@/lib/api/v2/fixture";
import { t } from "@/lib/v2/i18n";
import { compareShadow, deleteLoadLog, dismissLearnedRule, previewLoadLog, uploadLoadLog, type LearnedRule, type LoadLog, type LogColumnMap, type LogPreview, type Match } from "@/lib/api/v2/shadow-load";
import { getLoadEvents } from "@/lib/api/v2/migration";
import { Button, Card, Chip, DataTable, EmptyState, Field, FieldChip, FileDrop, Input, Select, Sheet, StatTile, useToast } from "@/ui/kit";
import { Gate, when } from "./common";
import { invalidateLoad, useLearned, useLoadLogs } from "./hooks";

const ratio = (n: number | null | undefined): string => (n === null || n === undefined ? t("n/a") : formatPct(n * 100));
const code = (c: string | null, n: string | null): string => (c && n ? `${c} ${n}` : t("No message number"));
type MapKey = "msg_type" | "msg_class" | "msg_no" | "msg_text" | "target_table" | "time";
const MAP_LABEL = (k: MapKey): string => (k === "msg_type" ? t("Message type column") : k === "msg_class" ? t("Message class column") : k === "msg_no" ? t("Message number column") : k === "msg_text" ? t("Message text column") : k === "target_table" ? t("Table column") : t("Time column"));
const MAP_KEYS: MapKey[] = ["msg_type", "msg_class", "msg_no", "msg_text", "target_table", "time"];
const statusLabel = (s: LoadLog["status"]): string => (s === "parsed" ? t("Read") : s === "failed" ? t("Failed") : s === "parsing" ? t("Reading") : t("Queued"));

function UploadSheet({ runId, open, onClose }: { runId: string; open: boolean; onClose: () => void }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const events = useQuery({ queryKey: ["ui", "load", fx, "events"], queryFn: getLoadEvents, enabled: open });
  const mine = (events.data?.items ?? []).filter((e) => e.run_id === runId);
  const [file, setFile] = useState<File | null>(null);
  const [exportId, setExportId] = useState("");
  const [table, setTable] = useState("");
  const [keys, setKeys] = useState<string[]>([]);
  const [map, setMap] = useState<Partial<Record<MapKey, string>>>({});
  const preview = useMutation({
    mutationFn: (f: File) => previewLoadLog(f),
    onSuccess: (p: LogPreview) => { setKeys(p.suggested_map.key ?? []); setMap(Object.fromEntries(MAP_KEYS.map((k) => [k, p.suggested_map[k] ?? ""]))); },
  });
  const send = useMutation({
    mutationFn: () => uploadLoadLog(runId, file as File, { column_map: { key: keys, ...Object.fromEntries(MAP_KEYS.filter((k) => map[k]).map((k) => [k, map[k]])) } as LogColumnMap, export_id: exportId || mine[0]?.id, target_table: table }),
    onSuccess: () => { toast(t("The log was uploaded and is being read."), "info"); invalidateLoad(qc); onClose(); },
    onError: (e) => toast(errorSentence(e, t("The log could not be uploaded.")), "bad"),
  });
  const p = preview.data;
  const ok = !!file && keys.length > 0 && (!!map.msg_type || !!map.msg_text) && !!table.trim() && mine.length > 0;
  const why = !file ? t("Choose a file first.") : !mine.length ? t("Hand over a load file first. The log is compared with it.") : !keys.length ? t("Choose the key columns.") : !(map.msg_type || map.msg_text) ? t("Choose a message type or a message text column.") : !table.trim() ? t("Enter the target table the log is for.") : send.isPending ? t("Working…") : undefined;
  const opts = (blank: string) => [{ value: "", label: blank }, ...(p?.headers ?? []).map((h) => ({ value: h, label: h }))];
  return (
    <Sheet open={open} onClose={onClose} label={t("Upload a load log")} closeLabel={t("Close")}>
      <div className="mx-col">
        <h2 className="mx-card-t">{t("Upload a load log")}</h2>
        <FileDrop accept=".csv,.tsv,.txt,.xlsx" label={t("Load log file")} status={file ? file.name : t("A CSV, tab-separated or Excel file with one row per message. It needs the record key and a message type or text.")} onFile={(f) => { setFile(f); if (f) preview.mutate(f); }} />
        {preview.isPending ? <p className="mx-muted" role="status">{t("Reading the first rows")}</p> : null}
        {preview.isError ? <p role="alert">{errorSentence(preview.error, t("The file could not be read."))}</p> : null}
        {p ? (
          <>
            {p.remembered ? <p className="mx-muted">{t("The column mapping from the last log with these headers is filled in.")}</p> : null}
            <DataTable label={t("First rows of the log")} height={180} rows={p.sample_rows.map((r, i) => ({ i, r }))} rowKey={(x) => String(x.i)} columns={p.headers.map((h, c) => ({ key: String(c), label: h, render: (x: { r: string[] }) => x.r[c] ?? "" }))} />
            <Field label={t("Key columns, in the order of the target table's key")}>
              <span className="mx-links">{p.headers.map((h) => <Chip key={h} selected={keys.includes(h)} onClick={() => setKeys(keys.includes(h) ? keys.filter((x) => x !== h) : [...keys, h])}>{h}</Chip>)}</span>
            </Field>
            {MAP_KEYS.map((k) => <Field key={k} label={MAP_LABEL(k)}><Select value={map[k] ?? ""} onChange={(e) => setMap({ ...map, [k]: e.target.value })} options={opts(t("Not in the file"))} /></Field>)}
            <Field label={t("Target table")} hint={t("The table the log reports on, for example MARA.")}><Input value={table} onChange={(e) => setTable(e.target.value.toUpperCase())} /></Field>
            {mine.length > 1 ? <Field label={t("Load file")}><Select value={exportId || mine[0].id} onChange={(e) => setExportId(e.target.value)} options={mine.map((e) => ({ value: e.id, label: e.filename }))} /></Field> : null}
            <div className="mx-actions"><Button variant="primary" disabled={!ok || send.isPending} title={why} onClick={() => send.mutate()}>{t("Upload the log")}</Button></div>
          </>
        ) : null}
      </div>
    </Sheet>
  );
}

function Compared({ m }: { m: Match }) {
  return (
    <div className="mx-col">
      <dl className="mx-tiles">
        <StatTile label={t("Match rate")} value={ratio(m.match_rate)} note={t("{n} records in scope", { n: formatInt(m.scope_records) })} />
        <StatTile label={t("Precision")} value={ratio(m.precision)} note={t("Of the records predicted to fail, how many did")} />
        <StatTile label={t("Recall")} value={ratio(m.recall)} note={t("Of the records that failed, how many were predicted")} />
      </dl>
      {m.successes === "inferred" ? <p className="w4-notice" role="note">{t("Successes are inferred from the error log. Reconcile against the target for a measured rate.")}</p> : null}
      <table className="w4-matrix" aria-label={t("Predicted against actual")}>
        <thead><tr><th scope="col">{t("Predicted against actual")}</th><th scope="col">{t("Failed")}</th><th scope="col">{t("Loaded")}</th></tr></thead>
        <tbody>
          <tr><th scope="row">{t("Predicted to fail")}</th><td>{formatInt(m.tp)}</td><td>{formatInt(m.fp)}</td></tr>
          <tr><th scope="row">{t("Not predicted")}</th><td>{formatInt(m.fn)}</td><td>{formatInt(m.tn)}</td></tr>
        </tbody>
      </table>
      {m.unresolved_keys.count ? <p className="w4-notice" role="alert">{t("{n} keys in the log did not match a record: {keys}. Check the key columns in the mapping.", { n: formatInt(m.unresolved_keys.count), keys: m.unresolved_keys.first.slice(0, 5).join(", ") })}</p> : null}
      {m.held_back_predicted ? <p className="mx-muted">{t("{n} records predicted to fail were held back and not sent. They are outside this comparison.", { n: formatInt(m.held_back_predicted) })}</p> : null}
      <h3 className="mx-card-t">{t("Failures we did not predict")}</h3>
      {m.unpredicted.length ? (
        <DataTable label={t("Failures we did not predict")} height={220} rows={m.unpredicted} rowKey={(u) => `${u.msg_class}|${u.msg_no}|${u.msg_text}`} columns={[
          { key: "m", label: t("Message"), render: (u) => <span><code className="w4-mono">{code(u.msg_class, u.msg_no)}</code> {u.msg_text ?? ""}</span> },
          { key: "r", label: t("Records"), align: "end", sort: (u) => u.records, render: (u) => formatInt(u.records) },
          { key: "s", label: t("Sample records"), render: (u) => u.samples.slice(0, 3).map((s) => <code key={s} className="w4-mono">{s} </code>) },
        ]} />
      ) : <p className="mx-muted">{t("Every failure in the log was predicted.")}</p>}
    </div>
  );
}

function Learned({ m }: { m: Match }) {
  const can = useCan();
  const toast = useToast();
  const qc = useQueryClient();
  const q = useLearned(true);
  const dismiss = useMutation({ mutationFn: (r: LearnedRule) => dismissLearnedRule(r.id, t("Dismissed from the load screen")), onSuccess: () => { toast(t("The rule was dismissed."), "good"); invalidateLoad(qc); }, onError: (e) => toast(errorSentence(e, t("The rule could not be dismissed.")), "bad") });
  return (
    <div className="mx-col">
      <h3 className="mx-card-t">{t("What was learned")}</h3>
      <p>{t("{a} message mappings, {b} rules added, {c} rules withdrawn.", { a: m.learned.message_maps, b: m.learned.rules_added, c: m.learned.rules_withdrawn })}</p>
      <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the learned rules")}>
        {q.data?.items.length ? (
          <DataTable<LearnedRule> label={t("Learned rules")} height={220} rows={q.data.items} rowKey={(r) => r.id} columns={[
            { key: "f", label: t("Field"), render: (r) => <FieldChip code={`${r.target_table}-${r.target_field}`} description={r.field_text ?? undefined} /> },
            { key: "v", label: t("Value"), render: (r) => (r.value === null ? <span className="mx-muted">{t("Personal value, not shown")}</span> : <code className="w4-mono">{r.value}</code>) },
            { key: "m", label: t("Message"), render: (r) => (r.msg_class ? <span><code className="w4-mono">{code(r.msg_class, r.msg_no)}</code> {r.msg_text ?? ""}</span> : <span className="mx-muted">{t("Not learned yet")}</span>) },
            { key: "s", label: t("Records"), align: "end", sort: (r) => r.support, render: (r) => formatInt(r.support) },
            { key: "d", label: t("Actions"), render: (r) => <Button variant="ghost" disabled={!can("manage_rules") || dismiss.isPending} title={can("manage_rules") ? undefined : roleReason("manage_rules")} onClick={() => dismiss.mutate(r)}>{t("Dismiss")}</Button> },
          ]} />
        ) : <p className="mx-muted">{t("No rule is active. A rule is learned when at least a minimum of failed records share a value that no loaded record has.")}</p>}
      </Gate>
    </div>
  );
}

export function ShadowAfter({ runId, match }: { runId: string; match: Match | null }) {
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const logs = useLoadLogs(runId);
  const compare = useMutation({ mutationFn: () => compareShadow(runId, null), onSuccess: () => { toast(t("The comparison was started."), "info"); invalidateLoad(qc); }, onError: (e) => toast(errorSentence(e, t("There is no log and no finished reconciliation to compare with.")), "bad") });
  const del = useMutation({ mutationFn: (id: string) => deleteLoadLog(id), onSuccess: () => invalidateLoad(qc), onError: (e) => toast(errorSentence(e, t("The log could not be removed.")), "bad") });
  const items = logs.data?.items ?? [];
  return (
    <Card title={t("After the mock")} sub={t("Set the load log against what was predicted")}
      action={<span className="w4-open">
        <Button variant="primary" disabled={!can("export")} title={can("export") ? undefined : roleReason("export")} onClick={() => setOpen(true)}>{t("Upload a load log")}</Button>
        <Button variant="secondary" disabled={!can("analyse") || compare.isPending} title={can("analyse") ? (compare.isPending ? t("Working…") : undefined) : roleReason("analyse")} onClick={() => compare.mutate()}>{t("Compare now")}</Button>
      </span>}>
      <Gate loading={logs.isLoading} error={logs.isError} retry={() => void logs.refetch()} what={t("the load logs")}>
        {items.length ? (
          <DataTable<LoadLog> label={t("Load logs")} height={200} rows={items} rowKey={(l) => l.id} columns={[
            { key: "f", label: t("Log"), render: (l) => l.filename ?? (l.source === "reconciliation" ? t("Reconciliation") : t("Staging load")) },
            { key: "s", label: t("Status"), render: (l) => (l.status === "failed" && l.error ? `${statusLabel(l.status)}: ${l.error}` : statusLabel(l.status)) },
            { key: "r", label: t("Records"), align: "end", render: (l) => formatInt(l.records) },
            { key: "e", label: t("Errors"), align: "end", render: (l) => formatInt(l.errors) },
            { key: "d", label: t("Date"), render: (l) => when(l.created_at) },
            { key: "x", label: t("Actions"), render: (l) => (l.source === "upload" ? <Button variant="ghost" disabled={!can("export") || del.isPending} title={can("export") ? undefined : roleReason("export")} onClick={() => del.mutate(l.id)}>{t("Remove")}</Button> : "") },
          ]} />
        ) : <EmptyState heading={t("No load log yet")} body={t("After the mock load, upload its error log. It needs the record key and a message type or text for each row.")} />}
      </Gate>
      {match ? <><Compared m={match} /><Learned m={match} /></> : null}
      <UploadSheet runId={runId} open={open} onClose={() => setOpen(false)} />
    </Card>
  );
}
