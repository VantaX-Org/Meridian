"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { exportComparison, getComparison, getRecordPair, patchPair, runPair, type CompareKind, type DiffRow, type KeyMap, type TableCompare } from "@/lib/api/v2/compare";
import { useFixture } from "@/lib/api/v2/fixture";
import { useCan } from "@/lib/permissions";
import { Button, Card, DataTable, DqsTriple, EmptyState, ErrorState, Field, FieldChip, Input, PageHeader, Select, Sheet, Skeleton, StatTile, Tabs, TrendArea, useAletheiaScope, useToast, ExportMenu } from "@/ui/kit";
import { Gate, humanize, pct, useHref, when, useBack } from "./common";
import { PairKeys } from "./PairKeys";
import { BehaviourPairs } from "./BehaviourPairs";
import { invalidateLoad, useDiffs, usePairLatest, usePairTrend } from "./hooks";
import { useCrumbs } from "@/ui/screens/flow";
import { KeyMappingBlock } from "./KeyMappingBlock";

const kindLabel = (k: CompareKind): string => (k === "missing" ? t("Missing in target") : k === "extra" ? t("Only in target") : t("Differs"));

/** One pair: source DQS, projected target DQS, actual target DQS and why they differ, then trend, differences and config. */
export function Pair({ id }: { id: string }) {
  useInterfaceLang();
  const back = useBack("/load/compare", t("Back to paired systems"));
  const q = usePairLatest(id);
  const tr = usePairTrend(id);
  const href = useHref();
  const qc = useQueryClient();
  const toast = useToast();
  const [tab, setTab] = useState("diffs");
  const [kind, setKind] = useState<"" | CompareKind>("");
  const [pick, setPick] = useState("");
  const [open, setOpen] = useState<DiffRow | null>(null);
  const [keysOf, setKeysOf] = useState<TableCompare | null>(null);
  const can = useCan();
  const fx = useFixture();
  // An older comparison, picked from the trend, replaces the latest one everywhere on the screen.
  const past = useQuery({ queryKey: ["ui", "load", fx, "comparison", pick], queryFn: () => getComparison(pick), enabled: !!pick });
  const cmp = (pick ? past.data : q.data?.comparison) ?? null;
  const pair = q.data?.pair ?? null;
  const filter = { kind: kind || undefined, limit: 200 };
  const diffs = useDiffs(cmp?.id ?? null, filter);
  const run = useMutation({ mutationFn: () => runPair(id), onSuccess: () => { toast(t("Comparison started"), "info"); invalidateLoad(qc); }, onError: () => toast(t("The comparison could not be started"), "bad") });
  const sc = cmp?.scores ?? pair?.last?.scores ?? null;
  const name = pair ? `${pair.source.name} ${t("to")} ${pair.target.name}` : "";

  useAletheiaScope({
    key: `load/compare/${id}`,
    label: t("Asking about {pair}", { pair: name }),
    suggestions: [t("Why do projected and actual target DQS differ?")],
    answer: () => {
      const r = sc?.reasons[0];
      return {
        text: sc ? t("Source {s}, projected target {p}, actual target {a}.", { s: pct(sc.source), p: pct(sc.projected), a: pct(sc.actual) }) + (r ? ` ${r.check_id} ${r.description}` : "") : t("This pair has not been compared yet."),
        evidence: (sc?.reasons ?? []).slice(0, 3).map((x) => `${x.check_id} ${pct(x.source_pass_rate)} ${t("to")} ${pct(x.target_pass_rate)}`),
      };
    },
  });

  const exp = async (f: string) => { if (cmp) await exportComparison(cmp.id, f as "xlsx" | "csv", filter); };
  const s = cmp?.summary;

  const crumbs = useCrumbs();
  return (
    <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the pair")} page>
      <PageHeader crumbs={crumbs("load", t("Pair"), { label: t("Paired systems"), href: href("/load/compare") })} back={back}
        title={name}
        context={pair ? <>{<FieldChip code={pair.module} description={humanize(pair.module)} />}{cmp ? `, ${t("compared {when}", { when: when(cmp.completed_at ?? cmp.created_at) })}` : ""}</> : null}
        actions={<>
          <Button variant="primary" onClick={() => run.mutate()} disabled={run.isPending} title={run.isPending ? t("Working…") : undefined}>{t("Run comparison")}</Button>
          <ExportMenu label={t("Export differences")} disabled={!cmp} tip={cmp ? undefined : t("Run a comparison first.")} formats={[{ id: "xlsx", label: t("Excel workbook") }, { id: "csv", label: t("CSV") }]} onExport={exp} />
          <Button variant="secondary" href={href("/load/compare")}>{t("All pairs")}</Button>
        </>}
      />
      <div className="mx-split">
        <div className="mx-col">
          <Card title={t("Source and target quality")} sub={t("Why the three scores differ")}>
            {sc ? (
              <>
                <DqsTriple
                  nameOf={humanize}
                  labels={{ source: t("Source DQS"), projected: t("Projected target DQS"), actual: t("Actual target DQS"), na: t("n/a"),
                    reasonSourceToProjected: sc.projected_reason ?? t("The projection applies the target rules to the source data."),
                    reasonProjectedToActual: t("The target holds what was loaded, not the projection.") }}
                  scores={[{ module: pair?.module ?? "", source: sc.source, projected: sc.projected, actual: sc.actual, actual_reason: sc.actual_reason ?? undefined }]}
                />
                {sc.reasons.length ? (
                  <DataTable
                    label={t("Why the scores differ")}
                    rows={sc.reasons}
                    rowKey={(x) => x.check_id}
                    columns={[
                      { key: "rule", label: t("Rule"), render: (x) => <FieldChip code={x.check_id} description={x.description ?? undefined} /> },
                      { key: "src", label: t("Source pass rate"), align: "end", render: (x) => pct(x.source_pass_rate) },
                      { key: "tgt", label: t("Target pass rate"), align: "end", render: (x) => pct(x.target_pass_rate) },
                    ]}
                  />
                ) : <p className="mx-muted">{t("No rule is reported as the reason for a gap.")}</p>}
              </>
            ) : <EmptyState heading={t("Not compared yet")} body={t("Run a comparison to see the differences.")} />}
          </Card>
          <Card title={t("Scores over comparisons")}>
            <TrendArea
              label={t("Actual target DQS over comparisons")}
              emptyLabel={t("Not enough comparisons to draw a trend yet.")}
              points={(tr.data?.points ?? []).filter((p) => p.actual !== null).map((p) => ({ axis: when(p.at), title: when(p.at), value: p.actual as number }))}
            />
          </Card>
          <KeyMappingBlock km={cmp?.key_mapping} />
          {s ? (
            <Card title={t("Comparison")}>
              <dl className="mx-tiles">
                <StatTile label={t("Matched records")} value={s.matched} note={t("In both source and target")} />
                <StatTile label={t("Missing in target")} value={s.missing_in_target} note={t("In the source, not in the target")} />
                <StatTile label={t("Only in target")} value={s.extra_in_target} note={t("In the target, not in the source")} />
                <StatTile label={t("Differing fields")} value={s.differing_fields} note={t("Values that differ on matched records")} />
              </dl>
            </Card>
          ) : null}
        </div>
        <div className="mx-col">
          <Card title={t("Detail")}>
            {(tr.data?.points.length ?? 0) > 1 ? (
              <Select aria-label={t("Which comparison")} value={pick} onChange={(e) => setPick(e.target.value)}
                options={[{ value: "", label: t("Latest comparison") }, ...(tr.data?.points ?? []).map((p) => ({ value: p.comparison_id, label: t("Comparison of {when}", { when: when(p.at) }) }))]} />
            ) : null}
            <Tabs idBase="mx-pair" label={t("Pair detail")} value={tab} onChange={setTab} items={[{ id: "diffs", label: t("Differences"), badge: diffs.data ? String(diffs.data.total) : undefined }, { id: "tables", label: t("Tables") }, { id: "config", label: t("Config") }, { id: "keys", label: t("Keys") }]} />
            {tab === "diffs" ? (
              <div id="mx-pair-panel-diffs" role="tabpanel">
                <Select aria-label={t("Kind of difference")} value={kind} onChange={(e) => setKind(e.target.value as "" | CompareKind)} options={[{ value: "", label: t("All differences") }, ...(["missing", "extra", "differing"] as CompareKind[]).map((k) => ({ value: k, label: kindLabel(k) }))]} />
                {diffs.data?.rows.length ? (
                  <DataTable<DiffRow>
                    label={t("Differences")}
                    rows={diffs.data.rows}
                    rowKey={(r) => `${r.table}|${r.key}|${r.field ?? ""}|${r.kind}`}
                    onSelect={setOpen}
                    columns={[
                      { key: "table", label: t("Table"), render: (r) => <FieldChip code={r.table} description={r.table_text} /> },
                      { key: "key", label: t("Record"), render: (r) => <code className="mx-code">{r.key}</code> },
                      { key: "field", label: t("Field"), render: (r) => (r.field ? <FieldChip code={r.field} description={r.field_text} /> : "") },
                      { key: "kind", label: t("Difference"), render: (r) => kindLabel(r.kind) },
                      { key: "source", label: t("Source value"), render: (r) => r.source ?? "" },
                      { key: "target", label: t("Target value"), render: (r) => r.target ?? "" },
                    ]}
                  />
                ) : <EmptyState heading={cmp ? t("No differences found") : t("Run a comparison to see differences")} body={t("Run a comparison, or change the filter, to see differences.")} />}
              </div>
            ) : null}
            {tab === "tables" ? (
              <div id="mx-pair-panel-tables" role="tabpanel">
                {cmp?.tables.length ? (
                  <DataTable
                    label={t("Compared tables")}
                    rows={cmp.tables}
                    rowKey={(r) => r.table}
                    columns={[
                      { key: "table", label: t("Table"), render: (r) => <FieldChip code={r.table} description={r.description} /> },
                      { key: "records", label: t("Records"), align: "end", render: (r) => String(r.records_total) },
                      { key: "fields", label: t("Fields differing"), align: "end", render: (r) => String(r.fields.reduce((n, f) => n + f.differing, 0)) },
                      { key: "keys", label: t("Record key"), render: (r) => <KeyChips map={pair?.key_map} table={r} /> },
                      { key: "note", label: t("Note"), render: (r) => (r.comparable ? "" : r.reason ?? t("Not comparable")) },
                      ...(can("analyse") ? [{ key: "edit", label: t("Change"), render: (r: TableCompare) => <Button variant="ghost" onClick={() => setKeysOf(r)}>{t("Map keys")}</Button> }] : []),
                    ]}
                  />
                ) : <EmptyState heading={t("No tables compared yet")} body={t("Run a comparison to see each table.")} />}
              </div>
            ) : null}
            {tab === "keys" ? <PairKeys sourceId={pair?.source.id ?? ""} targetId={pair?.target.id ?? ""} /> : null}
            {tab === "config" ? (
              <div id="mx-pair-panel-config" role="tabpanel">
                {cmp?.config?.available && cmp.config.objects?.length ? (
                  <DataTable
                    label={t("Configuration objects")}
                    rows={cmp.config.objects}
                    rowKey={(r) => r.object}
                    columns={[
                      { key: "object", label: t("Object"), render: (r) => <FieldChip code={r.object} description={r.description} /> },
                      { key: "in_source", label: t("In source"), align: "end", render: (r) => String(r.in_source) },
                      { key: "in_target", label: t("In target"), align: "end", render: (r) => String(r.in_target) },
                      { key: "missing", label: t("Missing in target"), align: "end", render: (r) => String(r.missing) },
                      { key: "only", label: t("Only in target"), align: "end", render: (r) => String(r.only_in_target) },
                    ]}
                  />
                ) : <EmptyState heading={t("No configuration comparison")} body={cmp?.config?.reason} />}
                <BehaviourPairs systemId={pair?.source.id ?? ""} />
              </div>
            ) : null}
          </Card>
        </div>
      </div>
      {cmp && open ? <RecordSheet cid={cmp.id} row={open} onClose={() => setOpen(null)} /> : null}
      {pair && keysOf ? <KeySheet pairId={pair.id} keyMap={pair.key_map} table={keysOf} onClose={() => setKeysOf(null)} /> : null}
    </Gate>
  );
}

const keysFor = (map: KeyMap | undefined, tb: TableCompare) => map?.[tb.table] ?? { source: tb.source_keys, target: tb.target_keys };

function KeyChips({ map, table }: { map?: KeyMap; table: TableCompare }) {
  const k = keysFor(map, table);
  const desc = (f: string) => table.fields.find((x) => x.field === f)?.description;
  return <>{k.source.map((f) => <FieldChip key={`s${f}`} code={f} description={desc(f)} />)}{k.source.join() !== k.target.join() ? <> {t("to")} {k.target.map((f) => <FieldChip key={`t${f}`} code={f} description={desc(f)} />)}</> : null}</>;
}

/** One record side by side: every field of the table in source and target, with the verdict. */
function RecordSheet({ cid, row, onClose }: { cid: string; row: DiffRow; onClose: () => void }) {
  const fx = useFixture();
  const r = useQuery({ queryKey: ["ui", "load", fx, "record-pair", cid, row.table, row.key], queryFn: () => getRecordPair(cid, row.table, row.key) });
  const verdict = (v: string) => (v === "equal" ? t("Same") : v === "differing" ? t("Differs") : v === "transformed" ? t("Changed by the mapping") : v === "missing" ? t("Missing in target") : v === "extra" ? t("Only in target") : v);
  return (
    <Sheet open onClose={onClose} label={t("Record {key} in source and target", { key: row.key })} closeLabel={t("Close")}>
      <Card title={row.key}>
      <p><FieldChip code={row.table} description={row.table_text} /></p>
      {r.isError ? <ErrorState heading={t("The record could not be loaded")} retryLabel={t("Try again")} onRetry={() => void r.refetch()} /> : !r.data ? <Skeleton label={t("Loading the record")} /> : (
        <>
          <p className="mx-muted">{!r.data.in_target ? t("This record is in the source only.") : !r.data.in_source ? t("This record is in the target only.") : t("This record is in both systems.")}</p>
          <DataTable label={t("Fields of this record")} rows={r.data.fields} rowKey={(f) => f.field} height={420}
            columns={[
              { key: "field", label: t("Field"), render: (f) => <FieldChip code={f.field} description={f.description} /> },
              { key: "source", label: t("Source value"), render: (f) => f.source ?? "" },
              { key: "target", label: t("Target value"), render: (f) => f.target ?? "" },
              { key: "verdict", label: t("Difference"), render: (f) => verdict(f.verdict) },
            ]} />
        </>
      )}
      </Card>
    </Sheet>
  );
}

const parse = (s: string) => s.split(/[\s,]+/).map((x) => x.trim().toUpperCase()).filter(Boolean);

/** Which fields identify a record of one table on each side. Only fields the comparison read for this table are accepted. */
function KeySheet({ pairId, keyMap, table, onClose }: { pairId: string; keyMap: KeyMap; table: TableCompare; onClose: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const k = keysFor(keyMap, table);
  const [src, setSrc] = useState(k.source.join(", "));
  const [tgt, setTgt] = useState(k.target.join(", "));
  const known = new Set([...table.source_keys, ...table.target_keys, ...table.fields.map((f) => f.field)]);
  const unknown = [...parse(src), ...parse(tgt)].filter((f) => !known.has(f));
  const bad = unknown.length ? t("Not a field of {table}: {fields}", { table: table.table, fields: unknown.join(", ") }) : undefined;
  const save = useMutation({
    mutationFn: () => patchPair(pairId, { ...keyMap, [table.table]: { source: parse(src), target: parse(tgt) } }),
    onSuccess: () => { toast(t("Record keys saved. Run the comparison again to use them."), "good"); invalidateLoad(qc); onClose(); },
    onError: () => toast(t("The record keys could not be saved"), "bad"),
  });
  return (
    <Sheet open onClose={onClose} label={t("Record keys of {table}", { table: table.table })} closeLabel={t("Close")}>
      <Card title={t("Record keys")}>
      <p><FieldChip code={table.table} description={table.description} /></p>
      <p className="mx-muted">{t("Name the fields that identify one record in each system, separated by commas.")}</p>
      <Field label={t("Key fields in the source")} error={bad}><Input value={src} onChange={(e) => setSrc(e.target.value)} /></Field>
      <Field label={t("Key fields in the target")}><Input value={tgt} onChange={(e) => setTgt(e.target.value)} /></Field>
      <Button variant="primary" disabled={!!bad || !parse(src).length || parse(src).length !== parse(tgt).length || save.isPending} title={bad ?? (!parse(src).length || parse(src).length !== parse(tgt).length ? t("Enter the same number of source and target keys.") : save.isPending ? t("Working…") : undefined)} onClick={() => save.mutate()}>{t("Save keys")}</Button>
      </Card>
    </Sheet>
  );
}
