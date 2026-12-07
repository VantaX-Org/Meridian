"use client";

/** Noon line Lineage: the field lineage in five columns, what a failing rule reaches, and what guards the move. */
import { useState } from "react";
import { whole } from "@/lib/v2/format";
import { getCatalogueTables } from "@/lib/api/v2/catalogue";
import { getFirewallSummary } from "@/lib/api/v2/dq-firewall";
import { getFieldLineage, type FieldLineageRow, type FieldLineageTable } from "@/lib/api/v2/field-lineage";
import { getBlastRadius, getImpact, getLineageModel, type ImpactRow } from "@/lib/api/v2/lineage";
import { useLoadRuns } from "@/lib/api/next/load";
import { moduleText } from "@/lib/v2/labels";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { AletheiaInline, BarList, Button, Card, Code, DataTable, Field, PageHeader, Select, StatTile, useAletheia, useAletheiaScope } from "@/ui/kit";
import { useCrumbs } from "@/ui/screens/flow";
import { useHref } from "@/ui/screens/load/common";
import { Panel, useMove } from "./shared";

const MODULES = ["material_master", "customer_master", "vendor_master"];
const num = (n: number) => whole(n);
interface FlatField extends FieldLineageRow { table: string; table_text: string }
const flatten = (tables: FieldLineageTable[]): FlatField[] =>
  tables.flatMap((tb) => tb.fields.map((f) => ({ ...f, table: tb.table, table_text: tb.text })));

export function Lineage() {
  useInterfaceLang();
  const href = useHref();
  const crumbs = useCrumbs();
  const chat = useAletheia();
  const runs = useLoadRuns();
  const version = runs.data?.find((r) => r.source_version_id)?.source_version_id ?? "";
  const [mod, setMod] = useState(MODULES[0]);
  const [check, setCheck] = useState("");
  const model = useMove(["lineage", "model"], getLineageModel);
  const fields = useMove(["lineage", "fields", mod], () => getFieldLineage(mod));
  const impact = useMove(["lineage", "impact", version], () => getImpact(version), !!version);
  const blast = useMove(["lineage", "blast", version, check], () => getBlastRadius(version, check), !!version && !!check);
  const cat = useMove(["lineage", "catalogue"], () => getCatalogueTables({ limit: 8 }));
  const fw = useMove(["lineage", "firewall"], getFirewallSummary);

  const topRule = (fields.data ? flatten(fields.data.tables) : []).filter((f) => f.rule_count > 0).sort((a, b) => b.rule_count - a.rule_count)[0];
  useAletheiaScope({
    key: "map/lineage",
    label: t("Asking about lineage"),
    suggestions: [t("Which field reaches the most rules?")],
    answer: () => topRule
      ? { text: t("{field} in {table} is read by {n} rules.", { field: topRule.field, table: topRule.table, n: topRule.rule_count }), evidence: topRule.rule_ids.slice(0, 5) }
      : { text: t("No field in this object is read by a rule yet."), evidence: [] },
  });

  const impactRows = (impact.data?.kpis ?? []).slice().sort((a, b) => b.records_affected - a.records_affected);
  return (
    <>
      <PageHeader variant="stage" crumbs={crumbs("load")} title={t("Lineage")}
        lead={t("Follow a field from its table to the rules that read it and the processes it feeds.")}
        actions={<Button variant="primary" size="xl" href={href("/work/findings")} title={t("Open the findings and fix the failing field where it starts")}>{t("Fix at the source")}</Button>} />
      <AletheiaInline variant="strip" title={t("Aletheia")} scope={t("lineage")} question={null}
        empty={t("There is nothing to explain yet. Pick an object to see its lineage.")}
        answer={topRule ? [t("{field} in {table} is read by {n} rules.", { field: topRule.field, table: topRule.table, n: topRule.rule_count })] : []}
        evidenceLabel={t("Evidence")} evidence={(topRule?.rule_ids.slice(0, 5) ?? []).map((id) => ({ id, label: id }))}
        actions={[
          { id: "journeys", label: t("Open the journey map"), href: href("/map/journeys"), title: t("See every screen grouped by who comes in and why") },
          { id: "chat", label: t("Ask Aletheia more"), onClick: () => chat.setOpen(true), title: t("Open the chat scoped to lineage") },
        ]}
        askLabel={t("Ask about lineage")} askPlaceholder={t("Ask about lineage")} askButton={t("Ask")} onAsk={(q) => void chat.ask(q)} />

      <Card title={t("Field lineage")} sub={t("Field, table, check table, rules, owner")}
        action={<Field label={t("Object")}><Select value={mod} onChange={(e) => { setMod(e.target.value); setCheck(""); }} options={MODULES.map((m) => ({ value: m, label: moduleText(m) }))} /></Field>}>
        <Panel q={fields} what={t("the field lineage")} isEmpty={(d) => d.tables.length === 0}
          empty={{ heading: t("No lineage for this object"), body: t("Pick another object, or run an extraction so the fields are known.") }}>
          {(d) => (
            <DataTable<FlatField> id="lineage-fields" viewMenu label={t("Field lineage")} rows={flatten(d.tables)} rowKey={(f) => `${f.table}.${f.field}`} height={420}
              columns={[
                { key: "f", label: t("Field"), sort: (f) => f.field, render: (f) => <Code code={f.field} description={f.text || t("No description")} /> },
                { key: "t", label: t("Table"), sort: (f) => f.table, render: (f) => <Code code={f.table} description={f.table_text || t("No description")} /> },
                { key: "c", label: t("Check table"), render: (f) => f.check_table ? <Code code={f.check_table} description={f.check_table_text || t("No description")} /> : <span className="mx-muted">{t("None")}</span> },
                { key: "r", label: t("Rules"), align: "end", sort: (f) => f.rule_count, render: (f) => f.rule_ids.length ? (
                  <span className="mx-row-acts">{f.rule_ids.slice(0, 3).map((id) => (
                    <Button key={id} variant="ghost" onClick={() => setCheck(id)} title={t("Show what {rule} reaches if it fails", { rule: id })}>{id}</Button>
                  ))}<span className="mx-num">{f.rule_count}</span></span>
                ) : <span className="mx-muted">0</span> },
                { key: "o", label: t("Owner"), sort: (f) => f.owner ?? "", render: (f) => f.owner ?? <span className="mx-muted">{t("No owner")}</span> },
              ]} />
          )}
        </Panel>
      </Card>

      <Card title={t("Blast radius")} sub={check ? check : t("Choose a rule in the table above")}>
        {!version ? <p className="mx-muted">{t("No run has been analysed yet, so there is no blast radius to show.")}</p> : !check ? <p className="mx-muted">{t("Choose a rule in the table above to see the tables and steps it reaches.")}</p> : (
          <Panel q={blast} what={t("the blast radius")} isEmpty={(d) => d.targets.length === 0}
            empty={{ heading: t("This rule reaches no other table"), body: t("Its failing records stay inside one table.") }}>
            {(d) => (
              <>
                <p>{t("{n} failing records. Steps touched: {steps}.", { n: num(d.failing_records), steps: d.steps_touched.join(", ") || t("None") })}</p>
                <DataTable id="lineage-blast" label={t("Tables reached")} rows={d.targets} rowKey={(x) => x.table}
                  columns={[
                    { key: "t", label: t("Table"), render: (x) => <Code code={x.table} description={x.label || t("No description")} /> },
                    { key: "s", label: t("Step"), render: (x) => x.step ?? "" },
                    { key: "n", label: t("Rows"), align: "end", sort: (x) => x.rows, render: (x) => num(x.rows) },
                    { key: "k", label: t("Status"), render: (x) => x.status === "ok" ? t("Joined") : x.status === "not_joinable" ? t("Cannot join") : t("Not extracted") },
                  ]} />
              </>
            )}
          </Panel>
        )}
      </Card>

      <Card title={t("What the failing checks reach")} sub={version ? t("KPIs behind the latest run") : t("No run yet")}>
        {!version ? <p className="mx-muted">{t("No run has been analysed yet.")}</p> : (
          <Panel q={impact} what={t("the impact")} isEmpty={(d) => d.kpis.length === 0}
            empty={{ heading: t("No failing check reaches a KPI"), body: t("When a rule fails, the KPIs it feeds appear here.") }}>
            {() => (
              <BarList label={t("Records affected per KPI")} items={impactRows.map((k: ImpactRow) => ({ id: k.id, label: k.label, value: k.records_affected, display: num(k.records_affected) }))} />
            )}
          </Panel>
        )}
      </Card>

      <div className="mx-col">
        <Panel q={model} what={t("the lineage model")}>
          {(m) => (
            <dl className="mx-tiles">
              <StatTile label={t("Edges")} value={num(m.edge_count)} note={t("Links in the lineage model")} />
              <StatTile label={t("KPIs")} value={num(m.kpis.length)} note={t("Measures the model can trace")} />
              <StatTile label={t("Processes")} value={num(m.processes.length)} note={t("Business processes the model can trace")} />
              <StatTile label={t("Tables in the catalogue")} value={cat.data ? num(cat.data.total) : t("Unavailable")} note={t("Tables the catalogue lists")} />
            </dl>
          )}
        </Panel>
        <Card title={t("Largest catalogue tables")} sub={t("Where the lineage starts")}>
          <Panel q={cat} what={t("the catalogue")} isEmpty={(d) => d.tables.length === 0} empty={{ heading: t("The catalogue is empty"), body: t("Connect a system to list its tables.") }}>
            {(d) => (
              <DataTable id="lineage-catalogue" label={t("Catalogue tables")} rows={d.tables} rowKey={(x) => x.table}
                columns={[
                  { key: "t", label: t("Table"), render: (x) => <Code code={x.table} description={x.description || t("No description")} /> },
                  { key: "f", label: t("Fields"), align: "end", sort: (x) => x.field_count, render: (x) => num(x.field_count) },
                  { key: "r", label: t("Rules"), align: "end", sort: (x) => x.rule_count, render: (x) => num(x.rule_count) },
                ]} />
            )}
          </Panel>
        </Card>
        <Card title={t("Data quality firewall")} sub={t("Records stopped before they reach the new system")}>
          <Panel q={fw} what={t("the firewall")}>
            {(s) => (
              <>
                <dl className="mx-tiles">
                  <StatTile label={t("Calls in 24 hours")} value={num(s.calls_24h)} note={t("Records checked by the gate in the last day")} />
                  <StatTile label={t("Held")} value={num(s.holds.held)} note={t("Change requests waiting for a steward")} />
                </dl>
                {s.top_rules.length ? <BarList label={t("Rules that block most")} items={s.top_rules.map((r) => ({ id: r.rule_id, label: r.rule_id, value: r.blocked, display: num(r.blocked), title: r.description }))} /> : <p className="mx-muted">{t("The gate has blocked nothing yet.")}</p>}
              </>
            )}
          </Panel>
        </Card>
        {impactRows[0] ? <p className="mx-muted">{t("Largest KPI at risk: {kpi}.", { kpi: impactRows[0].label })}</p> : null}
      </div>
    </>
  );
}
