"use client";

import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { deleteSavedView, exportFindings, getFindings, getFindingsAggregate, getRunCauseClusters, getSavedViews, postSavedView, searchWork, type FindingRow } from "@/lib/api/v2/findings";
import { getGroups, postAcceptAll, postSetValue, postUndo, type WorkGroup } from "@/lib/api/v2/work";
import { t } from "@/lib/v2/i18n";
import { whole } from "@/lib/v2/format";
import { labelText } from "@/lib/v2/labels";
import { useCrumbs } from "@/ui/screens/flow";
import { Button, Card, Chip, Confirm, DataTable, EmptyState, Field, Input, KpiStrip, PageHeader, SeverityPill, Select, UndoToast, useToast, ExportMenu } from "@/ui/kit";
import { Gate, refreshV2, useQ } from "@/ui/screens/people/common";
import "./findings.css";
import { fieldText, groupHint, sevLabel, sevOf } from "./shared";

const ROUTE = "/work/findings";
const SEVS = ["critical", "high", "medium", "low"];
type Ask = { kind: "accept" | "set" | "bulk"; rules: WorkGroup[]; value?: string };
interface Row extends FindingRow { group: WorkGroup | null }

/** Findings: every failing rule, worst first, with the fixes the engine proposes, a group panel to act on one rule and the causes rules share. */
export function FindingsBoard() {
  const crumbs = useCrumbs();
  const qc = useQueryClient();
  const toast = useToast();
  const [module, setModule] = useState("");
  const [severity, setSeverity] = useState("");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [vals, setVals] = useState<Record<string, string>>({});
  const [name, setName] = useState("");
  const [ask, setAsk] = useState<Ask | null>(null);
  const [undo, setUndo] = useState<string | null>(null);
  const filter = { module: module || undefined, severity: severity || undefined };
  const findings = useQ(["findings", module, severity], () => getFindings(filter));
  const groups = useQ(["findings-groups", module, severity], () => getGroups(filter));
  const agg = useQ(["findings-agg", module, severity], () => getFindingsAggregate(filter));
  const views = useQ(["findings-views"], () => getSavedViews(ROUTE));
  const hits = useQ(["findings-search", q], () => searchWork(q), q.trim().length >= 2);
  const runId = groups.data?.version_id ?? null;
  const clusters = useQ(["findings-clusters", runId], () => getRunCauseClusters(runId ?? ""), runId !== null);
  useEffect(() => { if (!undo) return; const h = window.setTimeout(() => setUndo(null), 8000); return () => window.clearTimeout(h); }, [undo]);

  const done = (msg: string, action?: string | null) => { toast(msg, "good"); setUndo(action ?? null); setAsk(null); setPicked([]); void refreshV2(qc); };
  const fail = () => { setAsk(null); toast(t("The change was not saved."), "bad"); };
  const act = useMutation({
    mutationFn: async (a: Ask) => {
      const out: { n: number; action: string | null } = { n: 0, action: null };
      for (const g of a.rules) {
        const r = a.kind === "set" ? await postSetValue(g.check_id, a.value ?? "", true, g.version_id) : await postAcceptAll(g.check_id, g.version_id);
        out.n += r.accepted ?? r.updated ?? 0;
        out.action = a.rules.length === 1 ? r.action_id ?? null : null;
      }
      return out;
    },
    onSuccess: (r) => done(t("{n} fixes applied", { n: r.n }), r.action),
    onError: fail,
  });
  const back = useMutation({ mutationFn: (id: string) => postUndo(id), onSuccess: () => { setUndo(null); toast(t("Fixes put back"), "good"); void refreshV2(qc); }, onError: fail });
  const save = useMutation({ mutationFn: () => postSavedView(ROUTE, name.trim(), { module, severity }), onSuccess: () => { setName(""); void refreshV2(qc); }, onError: fail });
  const drop = useMutation({ mutationFn: (id: string) => deleteSavedView(id), onSuccess: () => void refreshV2(qc), onError: fail });

  const byRule = new Map((groups.data?.groups ?? []).map((g) => [g.check_id, g]));
  const rows: Row[] = (findings.data?.findings ?? []).map((f) => ({ ...f, group: byRule.get(f.check_id) ?? null }));
  const modules = [...new Set((groups.data?.groups ?? []).map((g) => g.module))];
  const sel = rows.find((r) => r.id === open) ?? null;
  const share = (r: Row) => (r.group && r.group.records > 0 ? Math.round((r.group.proposed / r.group.records) * 100) : 0);
  const chosen = rows.filter((r) => picked.includes(r.id) && r.group).map((r) => r.group as WorkGroup);

  const filterBar = (
    <div className="mx-findbar">
      <Field label={t("Object")}>
        <Select value={module} onChange={(e) => setModule(e.target.value)} options={[{ value: "", label: t("All objects") }, ...modules.map((m) => ({ value: m, label: labelText(m) }))]} />
      </Field>
      <Field label={t("Severity")}>
        <Select value={severity} onChange={(e) => setSeverity(e.target.value)} options={[{ value: "", label: t("All severities") }, ...SEVS.map((s) => ({ value: s, label: sevLabel(s) }))]} />
      </Field>
      <Field label={t("Find a record")}><Input value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("Record key or name")} /></Field>
      <Field label={t("Save these filters as")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Button variant="secondary" disabled={!name.trim() || save.isPending} title={!name.trim() ? t("Type a name for the view first") : t("Save these filters as a view")} onClick={() => save.mutate()}>{t("Save view")}</Button>
      <ExportMenu formats={[{ id: "csv", label: "CSV" }, { id: "xlsx", label: t("Excel") }]} count={rows.length} summary={t("The failing rules under these filters")} onExport={(f) => exportFindings(filter, f === "xlsx" ? "xlsx" : "csv")} />
    </div>
  );

  return (
    <>
      <PageHeader crumbs={crumbs("work", t("Findings"))} title={t("Findings")} context={t("Every failing rule, worst first. Open one to fix the whole group.")} />
      <div className="mx-col">
        <KpiStrip label={t("Findings summary")} cells={[
          { label: t("Failing rules"), value: agg.data ? whole(agg.data.total) : null, note: t("Rules with at least one failing record") },
          { label: t("Records affected"), value: agg.data ? whole(agg.data.affected_records) : null, note: t("Records that fail any rule") },
          { label: t("Critical"), value: agg.data ? whole(agg.data.severity.critical) : null, note: t("Rules that block a load") },
        ]} />
        <Card title={t("Failing rules")} sub={t("Pick rows to fix several rules at once")}>
          <div className="mx-findviews">
            {(views.data?.views ?? []).map((v) => (
              <span key={v.id} className="mx-chips">
                <Chip selected={module === (v.filters.module ?? "") && severity === (v.filters.severity ?? "")} onClick={() => { setModule(v.filters.module ?? ""); setSeverity(v.filters.severity ?? ""); }}>{v.name}</Chip>
                <Button variant="ghost" aria-label={t("Delete view {name}", { name: v.name })} title={t("Delete view {name}", { name: v.name })} onClick={() => drop.mutate(v.id)}>{t("Remove")}</Button>
              </span>
            ))}
          </div>
          <div className="mx-col">
            {q.trim().length >= 2 ? (
              hits.data && hits.data.items.length > 0 ? (
                <DataTable<(typeof hits.data.items)[number]>
                  label={t("Matching records")}
                  rows={hits.data.items}
                  rowKey={(h) => `${h.module}:${h.record_key}`}
                  height={200}
                  columns={[
                    { key: "k", label: t("Record"), render: (h) => h.record_key },
                    { key: "n", label: t("Name"), render: (h) => h.name ?? "" },
                    { key: "o", label: t("Object"), render: (h) => labelText(h.module) },
                    { key: "i", label: t("Failing rules"), align: "end", render: (h) => whole(h.issues) },
                  ]}
                />
              ) : <p>{hits.isPending ? t("Searching") : t("No failing record matches.")}</p>
            ) : null}
          </div>
          <Gate q={findings} label={t("Loading the findings")}>
            {() => rows.length === 0 ? <EmptyState heading={t("No findings")} body={t("No rule fails under these filters.")} /> : (
              <DataTable<Row>
                label={t("Findings")}
                id="findings"
                lead={filterBar}
                rows={rows}
                rowKey={(r) => r.id}
                height={420}
                selection="multi"
                selectedKeys={picked}
                onSelectedKeys={setPicked}
                selected={open}
                onSelect={(r) => setOpen(r.id)}
                bulkActions={[{ id: "accept", label: t("Accept proposed fixes"), run: () => chosen.length > 0 && setAsk({ kind: "bulk", rules: chosen }) }]}
                columns={[
                  { key: "rule", label: t("Rule"), sort: (r) => r.check_id, render: (r) => <span title={`${r.check_id} ${r.business_name ?? ""}`}><span className="mx-rule-id">{r.check_id}</span><span className="mx-rule-text">{r.business_name ?? ""}</span></span> },
                  { key: "field", label: t("Field"), sort: (r) => r.group?.field ?? "", render: (r) => `${r.group?.field ?? ""} ${fieldText(r.group?.field, null)}` },
                  { key: "sev", label: t("Severity"), sort: (r) => SEVS.indexOf(r.severity), render: (r) => <SeverityPill sev={sevOf(r.severity)} label={sevLabel(r.severity)} /> },
                  { key: "n", label: t("Affected"), align: "end", sort: (r) => r.affected_count, render: (r) => whole(r.affected_count) },
                  { key: "auto", label: t("Auto-fix share"), align: "end", sort: share, render: (r) => `${share(r)}%` },
                ]}
              />
            )}
          </Gate>
        </Card>
        {sel ? (
          <Card title={t("{rule} group", { rule: sel.check_id })} sub={sel.group?.message ?? sel.remediation_text ?? undefined}>
            {sel.group ? (
              <div className="mx-col">
                <p>{t("{n} records fail this rule and {p} have a proposed fix.", { n: sel.group.records, p: sel.group.proposed })}</p>
                <div className="mx-chips">
                  <Button variant="primary" disabled={sel.group.proposed === 0 || act.isPending} title={sel.group.proposed === 0 ? t("Meridian has no suggested value for these records") : t("Accept Meridian's suggested value for every record of this rule")} onClick={() => setAsk({ kind: "accept", rules: [sel.group as WorkGroup] })}>{t("Accept all {n}", { n: sel.group.proposed })}</Button>
                  {(() => {
                    const g = sel.group;
                    const sug = g.suggested_value ?? "";
                    const v = vals[g.check_id] ?? sug;
                    const same = !!sug && v === sug;
                    const why = act.isPending ? t("A change is being saved") : !v.trim() ? t("Type a value to save it.") : undefined;
                    return (
                      <>
                        <Field label={t("Set one value for the blanks")} hint={groupHint(g)}>
                          <Input value={v} data-testid="group-value" placeholder={sug ? undefined : t("Type the correct value")} onChange={(e) => setVals({ ...vals, [g.check_id]: e.target.value })} />
                        </Field>
                        <Button variant={same ? "primary" : "secondary"} data-testid="group-set" disabled={!!why} title={why ?? (same ? t("Use Meridian's suggested value for every blank record of this rule") : t("Use the value you typed for every blank record of this rule"))} onClick={() => setAsk({ kind: "set", rules: [g], value: v })}>{same ? t("Accept suggestion") : t("Save value")}</Button>
                        {sug && !same ? <Button variant="ghost" title={t("Put Meridian's suggested value back in the box")} onClick={() => setVals({ ...vals, [g.check_id]: sug })}>{t("Reset to suggestion")}</Button> : null}
                      </>
                    );
                  })()}
                </div>
              </div>
            ) : <EmptyState heading={t("No group")} body={t("The work ledger has no group for this rule yet.")} />}
          </Card>
        ) : null}
        <Card title={t("Shared causes")} sub={t("Rules that fail on the same records usually share one cause")}>
          <Gate q={clusters} label={t("Loading the causes")}>
            {(c) => c.clusters.length === 0 ? <EmptyState heading={t("No shared cause")} body={t("No two rules fail on the same records.")} /> : (
              <DataTable<(typeof c.clusters)[number]>
                label={t("Cause clusters")}
                rows={c.clusters}
                rowKey={(x) => x.rule_ids.join(",")}
                height={240}
                columns={[
                  { key: "rules", label: t("Rules"), render: (x) => x.rule_ids.join(", ") },
                  { key: "n", label: t("Records in common"), align: "end", sort: (x) => x.shared_records, render: (x) => whole(x.shared_records) },
                  { key: "cause", label: t("Shared cause"), render: (x) => x.shared_cause?.text ?? t("Not known") },
                  { key: "fix", label: t("Suggested fix"), render: (x) => x.suggested_fix?.text ?? t("None") },
                ]}
              />
            )}
          </Gate>
        </Card>
        {undo ? <UndoToast message={t("Fixes applied")} actionLabel={t("Undo")} onAction={() => back.mutate(undo)} /> : null}
        <Confirm
          open={ask !== null}
          title={ask?.kind === "set" ? t("Set this value on {n} records?", { n: ask.rules.reduce((s, g) => s + g.records, 0) }) : t("Accept {n} proposed fixes?", { n: ask?.rules.reduce((s, g) => s + g.proposed, 0) ?? 0 })}
          confirmLabel={t("Apply")}
          cancelLabel={t("Cancel")}
          onCancel={() => setAsk(null)}
          onConfirm={() => ask && act.mutate(ask)}
        >
          <p>{t("Across {r} rules. You can undo for a short time after.", { r: ask?.rules.length ?? 0 })}</p>
        </Confirm>
      </div>
    </>
  );
}
