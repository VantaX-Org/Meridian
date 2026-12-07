"use client";

import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { getConfigSnapshot, type ConfigSnapshotTable } from "@/lib/api/v2/connectivity";
import { describeField, describeTable } from "@/lib/v2/sap-fields";
import { t } from "@/lib/v2/i18n";
import { whole } from "@/lib/v2/format";
import { Card, DataTable, EmptyState, ErrorState, FieldChip, Skeleton, type Column } from "@/ui/kit";
import { errMsg, when } from "./shared";

type Row = Record<string, unknown>;
const rowsOf = (d: unknown): Row[] => (Array.isArray(d) ? d.filter((r): r is Row => !!r && typeof r === "object" && !Array.isArray(r)) : []);
const cell = (v: unknown): string => (v == null ? "" : typeof v === "object" ? JSON.stringify(v) : String(v));

/** One configuration table as the connectivity service stored it: its columns are the keys the service read, each with its description. */
function SnapshotTable({ tb }: { tb: ConfigSnapshotTable }) {
  const rows = rowsOf(tb.data);
  const keys = [...new Set(rows.flatMap((r) => Object.keys(r)))];
  const cols: Column<Row>[] = keys.map((k) => {
    const d = describeField(`${tb.table}.${k}`);
    return { key: k, label: d ? `${k} ${d}` : k, render: (r) => cell(r[k]) };
  });
  return (
    <div className="mx-col">
      <p>
        <FieldChip code={tb.table} description={describeTable(tb.table) ?? undefined} />{" "}
        <span className="mx-muted">{t("{n} entries, read by {source} {when}", { n: whole(tb.record_count ?? rows.length), source: tb.source ?? t("unknown"), when: when(tb.synced_at) })}</span>
      </p>
      {rows.length ? <DataTable columns={cols} rows={rows} rowKey={(r) => JSON.stringify(r)} label={t("Configuration table {table}", { table: tb.table })} height={200} /> : null}
    </div>
  );
}

/** The configuration the connectivity service holds for one module of a system. */
export function ConfigSnapshotCard({ system, module, label }: { system: string; module: string; label: string }) {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["v2", "config-snapshot", fx, system, module] as const, queryFn: () => getConfigSnapshot(system, module) });
  return (
    <Card title={t("Configuration of {module}", { module: label || module })} sub={t("The configuration tables the last sync read for this module.")}>
      {q.isPending ? <Skeleton lines={3} label={t("Loading")} />
        : q.isError ? <ErrorState heading={errMsg(q.error)} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : !q.data.tables.length ? <EmptyState heading={t("No configuration is stored")} body={t("Sync the configuration of this module to read it.")} />
        : q.data.tables.map((tb) => <SnapshotTable key={tb.table} tb={tb} />)}
    </Card>
  );
}
