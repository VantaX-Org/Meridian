"use client";

import { t } from "@/lib/v2/i18n";
import { describeField, describeTable } from "@/lib/v2/sap-fields";
import type { SourceField } from "@/lib/api/v2/source-config";
import { Badge, Card, DataTable, EmptyState, ErrorState, FieldChip, FieldChips, Skeleton, type Column } from "@/ui/kit";
import { compactCount, score } from "@/ui/screens/object/format";
import type { ObjectRun } from "@/ui/screens/object/useObjectRun";
import { useSourceConfig } from "./hooks";
import { Lead } from "./Lead";
import { useTabChat } from "./TabFrame";

const LOW_FILL = 0.5;
const key = (f: SourceField) => `${f.table}.${f.field}`;
const tableText = (tab: string) => describeTable(tab) ?? undefined;

/** The object's customer fields and tables as the source configuration states them, and what the target needs that the source cannot feed. */
export function SourceConfig({ o, system, module }: { o: ObjectRun; system: string; module: string }) {
  const q = useSourceConfig(module, o.runId);
  const d = q.data;
  const fields = d?.fields ?? [];
  const unknown = Object.entries(d?.undeclared_columns ?? {}).flatMap(([table, cols]) => cols.map((c) => ({ table, field: c })));
  const unfed = Object.entries(d?.unfed_mandatory ?? {}).map(([target, reason]) => ({ target, reason }));
  const low = fields.filter((f) => f.fill_rate !== undefined && f.fill_rate < LOW_FILL);
  useTabChat(system, module, "source-config", o.label, [t("Which customer fields are mostly empty?")], () => ({
    text: low.length ? t("{n} customer fields are filled on fewer than half the rows.", { n: low.length }) : t("No customer field is filled on fewer than half the rows."),
    evidence: low.map((f) => `${key(f)}: ${score((f.fill_rate ?? 0) * 100)}%`),
  }));
  if (o.runsLoading || q.isLoading) return <Skeleton lines={6} label={t("Loading the source configuration")} />;
  if (q.isError) return <ErrorState heading={t("The source configuration could not be loaded.")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  if (!d) return <EmptyState heading={t("No run exists for this object yet.")} body={t("Pull the object to read its source configuration.")} />;

  const cols: Column<SourceField>[] = [
    { key: "f", label: t("Field"), render: (f) => <FieldChip code={key(f)} description={f.label ?? describeField(key(f)) ?? undefined} /> },
    { key: "e", label: t("Data element"), render: (f) => (f.data_element ? <FieldChip code={f.data_element} description={[f.type, f.length].filter((x) => x !== null).join(" ") || undefined} /> : t("Not stated")) },
    { key: "c", label: t("Check table"), render: (f) => (f.check_table ? <FieldChip code={f.check_table} description={tableText(f.check_table)} /> : t("None")) },
    { key: "v", label: t("Fixed values"), render: (f) => <FieldChips items={Object.entries(f.values).map(([code, text]) => ({ code, description: text }))} /> },
    {
      key: "r", label: t("Filled"), align: "end", sort: (f) => f.fill_rate ?? -1,
      render: (f) => (f.fill_rate === undefined ? t("Not extracted") : <span className="mx-num">{score(f.fill_rate * 100)}%</span>),
    },
    {
      key: "u", label: t("Used by"),
      render: (f) => (
        <span className="mx-col">
          {Object.entries(f.used_by ?? {}).map(([col, vals]) => (
            <span key={col}>
              <FieldChip code={col} description={describeField(`${f.table}.${col}`) ?? describeField(col) ?? undefined} />{" "}
              {Object.entries(vals).map(([v, n]) => t("{value}: {n} rows", { value: v, n: compactCount(n) })).join(", ")}
            </span>
          ))}
        </span>
      ),
    },
    { key: "s", label: t("Structure"), render: (f) => <span title={f.include_basis}>{f.include ?? t("Table itself")}</span> },
    { key: "p", label: t("Basis"), render: (f) => <Badge tone={f.provenance === "live" ? "go" : "neutral"}>{f.provenance === "live" ? t("Live dictionary") : t("SAP standard")}</Badge> },
  ];
  const structures = Object.entries(d.structures);
  return (
    <div className="mx-col">
      <Lead
        tab="source-config" title={t("Customer configuration")}
        sentence={t("{n} customer fields, {m} customer tables, {k} unknown columns.", { n: fields.length, m: d.custom_tables.length, k: unknown.length })}
        bars={[
          { id: "fields", label: t("Customer fields"), value: fields.length },
          { id: "low", label: t("Filled on fewer than half the rows"), value: low.length, tone: "warn" },
          { id: "unknown", label: t("Unknown columns"), value: unknown.length, tone: "warn" },
          { id: "unfed", label: t("Target-mandatory fields not fed"), value: unfed.length, tone: "bad" },
        ]}
      />
      <Card title={t("Customer fields")} sub={d.extracted ? t("Fill rate and use read from the extract of this run.") : t("This run has no extract; the dictionary answers alone.")}>
        {fields.length ? (
          <DataTable id="source-config-fields" columns={cols} rows={fields} rowKey={key} label={t("Customer fields")} height={420} />
        ) : <EmptyState heading={t("No customer fields on this object.")} body={t("The dictionary lists no ZZ or YY field on the tables this object reads.")} />}
      </Card>
      <Card title={t("Target-mandatory fields not fed")} sub={t("The target refuses a record without these, and no source field maps onto them.")}>
        {unfed.length ? (
          <ul className="mx-col">{unfed.map((u) => <li key={u.target}><FieldChip code={u.target} description={describeField(u.target) ?? undefined} /> {u.reason}</li>)}</ul>
        ) : <p className="mx-muted">{t("Every target-mandatory field has a source.")}</p>}
      </Card>
      <Card title={t("Unknown columns")} sub={t("Extracted, but not in the dictionary. Read the live dictionary to learn what they mean.")}>
        {unknown.length ? <FieldChips max={20} items={unknown.map((u) => ({ code: `${u.table}.${u.field}`, description: tableText(u.table) }))} /> : <p className="mx-muted">{t("Every extracted column is in the dictionary.")}</p>}
      </Card>
      <Card title={t("Customer tables")}>
        {d.custom_tables.length ? <FieldChips max={20} items={d.custom_tables.map((c) => ({ code: c, description: tableText(c) }))} /> : <p className="mx-muted">{t("No customer tables.")}</p>}
      </Card>
      <Card title={t("Structures")} sub={t("The .INCLUDE and .APPEND structures of each table, from the dictionary.")}>
        {structures.length ? (
          <ul className="mx-col">
            {structures.map(([tab, s]) => (
              <li key={tab}>
                <FieldChip code={tab} description={tableText(tab)} />{" "}
                {typeof s === "string" ? <span className="mx-muted">{t("Not read: the bundled dictionary carries no structure rows. Read the live dictionary.")}</span>
                  : s.map((x) => `${x.name} (${x.tabclass ?? x.row})`).join(", ")}
              </li>
            ))}
          </ul>
        ) : <p className="mx-muted">{t("No tables read.")}</p>}
      </Card>
    </div>
  );
}
