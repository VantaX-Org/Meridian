"use client";

import { useEffect, useState } from "react";
import { formatDate } from "@/lib/format";
import { downloadReconciliationWorkbook, noteProved, type Reconcile, type ReconcileCondition, type RuleScope, type SelectionLine } from "@/lib/api/v2/object";
import { useRuleReconcile } from "@/lib/v2/object-queries";
import { int } from "@/lib/v2/score";
import { describeField, describeTable } from "@/lib/v2/sap-fields";
import { t } from "@/lib/v2/i18n";
import { Button, DataTable, EmptyState, ErrorState, Field, FieldChip, Select, Skeleton, StatTile } from "@/ui/kit";
import { useCan } from "@/ui/screens/admin/common";

/** Prove in SAP: the SE16 selection, the counts and five failing keys of the rule in the run of one object. */

const OPTION_WORD: Record<string, () => string> = {
  initial: () => t("Initial value"),
  not_initial: () => t("Not initial"),
  in: () => t("One of (multiple selection)"),
  not_in: () => t("None of (multiple selection, exclude)"),
  EQ: () => t("Equal to"),
  NE: () => t("Not equal to"),
  GT: () => t("Greater than"),
  LT: () => t("Less than"),
  GE: () => t("Greater than or equal to"),
  LE: () => t("Less than or equal to"),
  CP: () => t("Pattern"),
};

const EXCLUDED_WORD: Record<string, () => string> = {
  deleted: () => t("flagged for deletion"),
  one_time_account: () => t("one-time accounts"),
  hidden_by_field_status: () => t("hidden by the field status"),
  customer_equipment: () => t("customer equipment"),
};

const str = (v: unknown): string => (v == null ? "" : typeof v === "string" ? v : JSON.stringify(v));

/** One condition SE16 cannot express, in the reader's language; the rule-specific logic keeps its English words. */
export function conditionText(c: ReconcileCondition): string {
  const p = c.params;
  const f = c.fields.join(", ");
  switch (c.kind) {
    case "pattern": return t("{field} does not match the pattern {pattern}", { field: f, pattern: str(p.pattern) });
    case "not_in_check_table": return p.table ? t("{field} has no entry in check table {table}: list {table} in SE16 and compare", { field: f, table: str(p.table) }) : t("{field} has no entry in its check table", { field: f });
    case "chars_not_in": return t("A character of {field} is not an allowed value", { field: f });
    case "format": return t("{field} is not a valid {format}", { field: f, format: str(p.format) });
    case "checksum": return t("{field} fails the {format} check digit", { field: f, format: str(p.format) });
    case "duplicate": return t("Two or more records share the same {fields}; in SE16N, output only these fields with the number of entries", { fields: f });
    case "missing_in_target": return t("{fields} has no record in {table}", { fields: f, table: str(p.table) });
    case "present_in_target": return t("{fields} has a record in {table}", { fields: f, table: str(p.table) });
    case "expression_true": return t("Records where {expression} holds", { expression: str(p.expression) });
    case "expression_false": return t("Records where {expression} does not hold", { expression: str(p.expression) });
    case "join": return t("Join {from} to {to}: SE16 reads one table at a time, so use SE16H or SQVI", { from: str(p.from_table), to: str(p.to_table) });
    case "status_exclusion": return t("Leave out records whose status in {table} marks them {label}", { table: str(p.table), label: str(p.label) });
    case "not_a_date": return t("A value of {field} that is not a date also fails", { field: f });
    case "time_of_day": return t("On the cut-off day itself, records fail when their time is before {cutoff}", { cutoff: str(p.cutoff) });
    case "older_than_hours": return t("{field} is more than {hours} hours before the run's as-of time", { field: f, hours: str(p.hours) });
    case "relative_date": return t("{field} is measured against the run's as-of date", { field: f });
    case "group_combination": return t("The combination {fields} is one of the groups of the field status", { fields: f });
    default: return t("Rule logic: {words}", { words: c.words });
  }
}

type Line = SelectionLine & { for: string; n: number };

function ProvePack({ p }: { p: Reconcile }) {
  const lines: Line[] = [
    ...p.population_selection.map((l, n) => ({ ...l, for: t("Population"), n })),
    ...p.failing_selection.map((l, n) => ({ ...l, for: t("Failing"), n: n + p.population_selection.length })),
  ];
  return (
    <>
      <p>
        {p.system === "cloud"
          ? t("{table} is read from a cloud system, so SE16 does not apply. Use the same selection in the source's own reporting.", { table: p.grain.table ?? "" })
          : p.se16
            ? t("One {transaction} selection on {table} gives the failing count.", { transaction: p.transaction ?? "SE16N", table: p.grain.table ?? "" })
            : t("{transaction} gives the closest selection; the conditions below say what SE16 alone cannot express.", { transaction: p.transaction ?? "SE16H" })}
      </p>
      <dl className="mx-tiles">
        <StatTile label={t("Run")} value={p.run_at ? formatDate(p.run_at, "date") : p.run_id} />
        <StatTile label={t("Record grain")} value={p.grain.table ? <FieldChip code={p.grain.table} description={describeTable(p.grain.table) ?? undefined} /> : t("n/a")}
          note={p.grain.key_fields.length ? t("one record per {keys}", { keys: p.grain.key_fields.join(", ") }) : undefined} />
        <StatTile label={t("Population")} value={t("{population} records checked", { population: int(p.population) })} />
        <StatTile label={t("Failing")} value={t("{failing} records", { failing: int(p.failing) })} />
        {Object.entries(p.excluded).map(([k, n]) => (
          <StatTile key={k} label={t("Left out")} value={t("{n} {why}", { n: int(n), why: EXCLUDED_WORD[k]?.() ?? k.replace(/_/g, " ") })} />
        ))}
      </dl>
      {p.tables.length ? <div className="mx-rules-row">{p.tables.map((tb) => <FieldChip key={tb} code={tb} description={describeTable(tb) ?? undefined} />)}</div> : null}
      {lines.length ? (
        <DataTable<Line>
          label={t("SE16 selection")}
          rows={lines}
          rowKey={(l) => String(l.n)}
          height={240}
          columns={[
            { key: "for", label: t("For"), render: (l) => l.for },
            { key: "field", label: t("Field"), render: (l) => <FieldChip code={`${l.table}-${l.field}`} description={describeField(`${l.table}.${l.field}`) ?? undefined} /> },
            { key: "op", label: t("Option"), render: (l) => OPTION_WORD[l.operator]?.() ?? l.operator },
            { key: "vals", label: t("Values"), render: (l) => (l.values.length ? l.values.map((v) => (v === "" ? t("(initial)") : v)).join(", ") : t("No value: the option says it")) },
          ]}
        />
      ) : <p className="mx-muted">{t("No selection: the rule judges every record of the table.")}</p>}
      {p.conditions.length ? (
        <>
          <h3 className="mx-card-t">{t("What SE16 cannot express")}</h3>
          <ul>{p.conditions.map((c, i) => <li key={`${c.kind}:${i}`}>{conditionText(c)}</li>)}</ul>
        </>
      ) : null}
      <h3 className="mx-card-t">{t("Five failing records")}</h3>
      {p.sample_keys.length ? (
        <ul>
          {p.sample_keys.map((k) => (
            <li key={k.raw}><code className="mx-code">{k.display}</code> <span className="mx-muted">{t("stored as {raw}", { raw: k.raw })}</span></li>
          ))}
        </ul>
      ) : <p className="mx-muted">{t("No failing record key is stored for this run.")}</p>}
    </>
  );
}

export function ProveTab({ id, scope }: { id: string; scope: RuleScope }) {
  const can = useCan();
  const objects = scope.objects;
  const [pick, setPick] = useState(0);
  const obj = objects[Math.min(pick, Math.max(0, objects.length - 1))];
  const q = useRuleReconcile(id, obj?.run_id);
  useEffect(() => { if (obj?.run_id) noteProved(obj.run_id, id); }, [obj?.run_id, id]);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  if (!obj) return <EmptyState heading={t("No run has measured this rule yet.")} body={t("Run an object that uses this rule to see its results.")} />;
  const download = () => {
    setBusy(true);
    setMsg(null);
    downloadReconciliationWorkbook(obj.run_id, 10)
      .then((name) => setMsg(t("Saved {name}.", { name })))
      .catch((e: unknown) => setMsg(e instanceof Error && e.message ? e.message : t("The workbook could not be built.")))
      .finally(() => setBusy(false));
  };
  return (
    <div className="mx-rules-form">
      {objects.length > 1 ? (
        <Field label={t("Object and run")}>
          <Select value={String(pick)} onChange={(e) => setPick(Number(e.target.value))}
            options={objects.map((o, i) => ({ value: String(i), label: t("{label} on {system}", { label: o.label, system: o.system_name ?? o.system_id }) }))} />
        </Field>
      ) : null}
      {q.isPending ? <Skeleton lines={3} label={t("Loading")} />
        : q.isError ? <ErrorState heading={q.error instanceof Error && q.error.message ? q.error.message : t("The reconciliation could not be read for this run.")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : <ProvePack p={q.data} />}
      {can("export") ? (
        <div className="mx-links">
          <Button variant="secondary" onClick={download} disabled={busy} title={busy ? t("Wait for the last action to finish.") : undefined}>{t("Download the reconciliation workbook")}</Button>
        </div>
      ) : null}
      <p className="mx-muted">{t("The workbook leads with the rules you opened here, then the ten rules with the most failing records in this run, with empty SE16 count and match columns for your team.")}</p>
      {msg ? <p role="status" className="mx-muted">{msg}</p> : null}
    </div>
  );
}
