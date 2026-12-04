"use client";

import { useState } from "react";
import { EXTENSION_MODULES, type ExtensionCell, type ExtensionMatrix, type ExtensionSummary, type OrgUnit } from "@/lib/api/v2/extensions";
import { t } from "@/lib/v2/i18n";
import { Badge, Card, DataTable, EmptyState, ErrorState, FieldChip, Select, Skeleton, type Column } from "@/ui/kit";
import { compactCount } from "@/ui/screens/object/format";
import type { ObjectRun } from "@/ui/screens/object/useObjectRun";
import { useExtensions } from "./hooks";
import { Lead } from "./Lead";
import { useTabChat } from "./TabFrame";

/** "" is a blank value in SAP, shown as a word so it is not mistaken for a missing cell. */
const shown = (v: string) => (v === "" ? t("blank") : v);

function Value({ value, text }: { value: string; text: string | null }) {
  return value === "" ? <span className="mx-muted">{t("blank")}</span> : <FieldChip code={value} description={text ?? undefined} />;
}

/** One org unit, every key part with its text: plant 1000 Isando, or sales org 1000 Equipment South Africa / 10 / 00. */
function Unit({ u }: { u: OrgUnit }) {
  return <span className="mx-fieldchips">{u.parts.map((p) => <FieldChip key={p.field} code={p.value} description={p.text ?? undefined} />)}</span>;
}

type MRow = { id: string; unit: OrgUnit | null };

function Matrix({ m }: { m: ExtensionMatrix }) {
  const cell = (c: ExtensionCell | undefined) => {
    if (!c) return <span className="mx-muted">{t("Not compared")}</span>;
    if (!c.outlier) return <Value value={c.value} text={c.value_text} />;
    const expect = c.majority === null ? t("No majority") : t("Majority {v}", { v: shown(c.majority) });
    return (
      <span className="mx-fieldchips" aria-label={t("{v} differs from the other extensions. {expect}", { v: shown(c.value), expect })}>
        <Value value={c.value} text={c.value_text} />
        <Badge tone="watch">{t("Differs")}</Badge>
      </span>
    );
  };
  const cols: Column<MRow>[] = [
    { key: "unit", label: t("Extension"), render: (r) => (r.unit ? <Unit u={r.unit} /> : <strong>{t("Majority")}</strong>) },
    ...m.fields.map((f): Column<MRow> => ({
      key: f.field,
      label: f.field,
      render: (r) => {
        if (r.unit) return cell(f.cells[r.unit.id]);
        if (f.majority !== null) return <Value value={f.majority} text={f.majority_text} />;
        // per-cell majorities differ (allowed_by partitions) or tie: say so instead of picking one
        const ms = new Set(Object.values(f.cells).map((c) => c.majority));
        return <span className="mx-muted">{ms.size > 1 && !ms.has(null) ? t("Differs by group") : t("No majority")}</span>;
      },
    })),
  ];
  const rows: MRow[] = [...m.org_units.map((u) => ({ id: u.id, unit: u })), { id: "majority-row", unit: null }];
  return (
    <Card title={m.table} sub={m.fields.map((f) => `${f.field}${f.field_text ? ` ${f.field_text}` : ""}`).join(", ")}>
      <DataTable id={`extensions-${m.table}`} columns={cols} rows={rows} rowKey={(r) => r.id} label={t("Extensions of {table}", { table: m.table })} />
    </Card>
  );
}

type SRow = ExtensionSummary;

/** Field deltas across a record's plant, company code and sales area extensions: summary, records, then one record's matrix. */
export function Extensions({ o, system, module }: { o: ObjectRun; system: string; module: string }) {
  const mod = module.replace(/-/g, "_");
  const supported = EXTENSION_MODULES.includes(mod);
  const [pick, setPick] = useState<string | null>(null);
  const list = useExtensions(o.runId, mod, null);
  const records = list.data?.records ?? [];
  const record = pick ?? records[0]?.record ?? null;
  const one = useExtensions(record ? o.runId : null, mod, record);
  const summary = list.data?.summary ?? [];
  const flagged = summary.filter((s) => s.evaluated && (s.extensions_flagged ?? 0) > 0);
  useTabChat(system, module, "extensions", o.label, [t("Which fields differ most across extensions?")], () => ({
    text: flagged.length ? t("{f} differs on {n} extensions.", { f: flagged[0].field, n: flagged[0].extensions_flagged ?? 0 }) : t("No extension deltas in this run."),
    evidence: flagged.slice(0, 3).map((s) => `${s.check_id} ${s.field}: ${s.extensions_flagged}`),
  }));
  if (!supported) return <EmptyState heading={t("Extensions apply to material and customer master only.")} body={t("Open material master or customer master to compare extensions.")} />;
  if (o.runsLoading || list.isLoading) return <Skeleton lines={6} label={t("Loading the extensions")} />;
  if (!o.runId) return <EmptyState heading={t("No run yet")} body={t("No run has finished for this scope yet. Extract a system and run an analysis to see it here.")} />;
  if (list.isError) return <ErrorState heading={t("The extensions could not be loaded.")} retryLabel={t("Try again")} onRetry={() => void list.refetch()} />;
  const cols: Column<SRow>[] = [
    { key: "f", label: t("Field"), render: (r) => <FieldChip code={r.field} description={r.field_text ?? undefined} /> },
    { key: "c", label: t("Rule"), render: (r) => <code className="mx-code">{r.check_id}</code> },
    { key: "m", label: t("Compared as"), render: (r) => (!r.evaluated ? t("Not evaluated") : r.mode === "must_match" ? t("Must match") : t("Against the majority")) },
    { key: "n", label: t("Records compared"), align: "end", sort: (r) => r.records_compared ?? -1, render: (r) => (r.evaluated ? <span className="mx-num">{compactCount(r.records_compared ?? 0)}</span> : "") },
    { key: "r", label: t("Records with a delta"), align: "end", sort: (r) => r.records_with_delta ?? -1, render: (r) => (r.evaluated ? <span className="mx-num">{compactCount(r.records_with_delta ?? 0)}</span> : "") },
    { key: "x", label: t("Extensions flagged"), align: "end", sort: (r) => r.extensions_flagged ?? -1, render: (r) => (r.evaluated ? <span className="mx-num">{compactCount(r.extensions_flagged ?? 0)}</span> : "") },
  ];
  const cur = records.find((r) => r.record === record);
  return (
    <div className="mx-col">
      <Lead tab="extensions" title={t("Fields that differ across extensions")}
        sentence={t("{n} records differ between their plants, company codes or sales areas.", { n: list.data?.records_with_delta ?? 0 })}
        bars={flagged.slice(0, 6).map((s) => ({ id: s.check_id, label: `${s.field}${s.field_text ? ` ${s.field_text}` : ""}`, value: s.extensions_flagged ?? 0, tone: "warn" as const }))} />
      <Card title={t("Delta fields")} sub={t("Each rule compares one field across a record's extensions.")}>
        <DataTable id="extension-fields" presets={[{ name: t("Most flagged first"), sort: { key: "x", dir: -1 } }]} columns={cols} rows={summary} rowKey={(r) => r.check_id} label={t("Delta fields")} />
      </Card>
      {records.length === 0 ? (
        <EmptyState heading={t("No record differs across its extensions.")} body={t("Every extended record holds the same values in each plant, company code and sales area.")} />
      ) : (
        <Card title={cur?.record_text ? `${cur.record} ${cur.record_text}` : record ?? ""} sub={cur ? t("{n} fields differ on {m} extensions", { n: cur.fields_with_delta, m: cur.extensions_flagged }) : undefined}
          action={<Select aria-label={t("Record")} value={record ?? ""} onChange={(e) => setPick(e.target.value)} options={records.map((r) => ({ value: r.record, label: r.record_text ? `${r.record} ${r.record_text}` : r.record }))} />}>
          {one.isLoading ? <Skeleton lines={4} label={t("Loading the record")} /> : one.isError ? (
            <ErrorState heading={t("The record could not be loaded.")} retryLabel={t("Try again")} onRetry={() => void one.refetch()} />
          ) : (
            <div className="mx-col">{(one.data?.record?.matrices ?? []).map((m) => <Matrix key={m.table} m={m} />)}</div>
          )}
        </Card>
      )}
    </div>
  );
}
