"use client";

import { AdvisoryChip } from "../rules/Advisory";
import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { deleteSavedView, exportFindings, getFindings, getFindingsAggregate, getRunCauseClusters, getSavedViews, postSavedView, searchWork, type FindingRow } from "@/lib/api/v2/findings";
import { getGroups, postAcceptAll, postSetValue, postUndo, type WorkGroup } from "@/lib/api/v2/work";
import { t } from "@/lib/v2/i18n";
import { RoleNote, roleReason, useCan } from "@/lib/permissions";
import { whole } from "@/lib/v2/format";
import { labelText } from "@/lib/v2/labels";
import { useCrumbs } from "@/ui/screens/flow";
import { acceptHighConfidenceBatch, getBatches } from "@/lib/api/v2/batches";
import { AletheiaInline, Button, Card, Chip, Confirm, DAsk, DGrid, DataTable, EmptyState, FailHeat, Field, FieldChip, Input, PageHeader, SeverityPill, Select, StageScore, UndoToast, useAletheia, useAletheiaScope, useToast, ExportMenu } from "@/ui/kit";
import { Gate, refreshV2, useQ } from "@/ui/screens/people/common";
import { ByCountryCard, PackageActions } from "./FindingsDepth";
import { FindingDepth } from "./FindingDepth";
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
  const chat = useAletheia();
  const can = useCan();
  const mayPropose = can("propose");
  const mayApprove = can("approve");
  const [module, setModule] = useState("");
  const [severity, setSeverity] = useState("");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [vals, setVals] = useState<Record<string, string>>({});
  const [name, setName] = useState("");
  const [ask, setAsk] = useState<Ask | null>(null);
  const [undo, setUndo] = useState<string | null>(null);
  const [showAdvisory, setShowAdvisory] = useState(false);
  const filter = { module: module || undefined, severity: severity || undefined };
  const findings = useQ(["findings", module, severity, showAdvisory], () => getFindings({ ...filter, advisory: showAdvisory ? "include" : undefined }));
  const groups = useQ(["findings-groups", module, severity], () => getGroups(filter));
  const agg = useQ(["findings-agg", module, severity], () => getFindingsAggregate(filter));
  const views = useQ(["findings-views"], () => getSavedViews(ROUTE));
  const hits = useQ(["findings-search", q], () => searchWork(q), q.trim().length >= 2);
  const batches = useQ(["findings-batches"], () => getBatches());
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

  const sure = useMutation({ mutationFn: (id: string) => acceptHighConfidenceBatch(id), onSuccess: (r) => { toast(t("{n} fixes applied", { n: r.accepted }), "good"); void refreshV2(qc); }, onError: () => toast(t("The change was not saved."), "bad") });
  const byRule = new Map((groups.data?.groups ?? []).map((g) => [g.check_id, g]));
  const rows: Row[] = (findings.data?.findings ?? []).map((f) => ({ ...f, group: byRule.get(f.check_id) ?? null }));
  const modules = [...new Set((groups.data?.groups ?? []).map((g) => g.module))];
  const sel = rows.find((r) => r.id === open) ?? null;
  const chosen = rows.filter((r) => picked.includes(r.id) && r.group).map((r) => r.group as WorkGroup);

  // Fix confidence: each rule's share of failing records that get one suggested value, weighted by its proposed records.
  const BANDS = [[0, 0.5], [0.5, 0.7], [0.7, 0.85], [0.85, 0.95], [0.95, 1.01]] as const;
  const gl = groups.data?.groups ?? [];
  const bandN = BANDS.map(([lo, hi]) => gl.filter((g) => g.proposed > 0 && (g.suggestion_share ?? 0) >= lo && (g.suggestion_share ?? 0) < hi).reduce((n, g) => n + g.proposed, 0));
  const sureRules = gl.filter((g) => g.proposed > 0 && (g.suggestion_share ?? 0) >= 0.95);
  const sureN = sureRules.reduce((n, g) => n + g.proposed, 0);
  const proposedAll = gl.reduce((n, g) => n + g.proposed, 0);
  const topBand = Math.max(1, ...bandN);
  const BASIS: Record<string, string> = { rule: t("Rule fix"), value_map: t("Value map"), cleaning: t("Cleaning engine") };
  const pct = (r: Row) => (r.group?.suggestion_share != null ? `${Math.round(r.group.suggestion_share * 100)}%` : t("None"));
  const top = [...sureRules].sort((a, b) => b.proposed - a.proposed)[0] ?? null;
  const biggest = [...gl].filter((g) => g.records > 0).sort((a, b) => b.records - a.records).slice(0, 12);
  const headline = agg.data && groups.data ? t("{n} failing rows. {p} have a fix Meridian can prove.", { n: whole(agg.data.affected_records), p: whole(sureN) }) : t("Findings");
  useAletheiaScope({
    key: "findings", label: t("Asking about findings"),
    suggestions: [t("Which rules are safe to accept?"), t("Which rules have no fix?")],
    answer: (p) => {
      if (p === t("Which rules are safe to accept?")) return { text: sureRules.length ? t("{r} rules have a suggested value on 95% or more of their records.", { r: sureRules.length }) : t("No rule reaches 95%."), evidence: sureRules.map((g) => g.check_id) };
      if (p === t("Which rules have no fix?")) { const none = gl.filter((g) => g.proposed === 0); return { text: t("{r} rules have no proposed fix.", { r: none.length }), evidence: none.slice(0, 8).map((g) => g.check_id) }; }
      return null;
    },
  });

  const filterBar = (
    <div className="mx-findbar">
      <Field label={t("Object")}>
        <Select value={module} onChange={(e) => setModule(e.target.value)} options={[{ value: "", label: t("All objects") }, ...modules.map((m) => ({ value: m, label: labelText(m) }))]} />
      </Field>
      <Field label={t("Severity")}>
        <Select value={severity} onChange={(e) => setSeverity(e.target.value)} options={[{ value: "", label: t("All severities") }, ...SEVS.map((s) => ({ value: s, label: sevLabel(s) }))]} />
      </Field>
      <Chip selected={showAdvisory} onClick={() => setShowAdvisory(!showAdvisory)}>{t("Advisory")}</Chip>
      <Field label={t("Find a record")}><Input value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("Record key or name")} /></Field>
      <Field label={t("Save these filters as")}><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Button variant="secondary" disabled={!name.trim() || save.isPending} title={!name.trim() ? t("Type a name for the view first") : t("Save these filters as a view")} onClick={() => save.mutate()}>{t("Save view")}</Button>
      <ExportMenu formats={[{ id: "csv", label: "CSV" }, { id: "xlsx", label: t("Excel") }]} count={rows.length} summary={t("The failing rules under these filters")} onExport={(f) => exportFindings(filter, f === "xlsx" ? "xlsx" : "csv")} />
    </div>
  );

  return (
    <>
      <PageHeader variant="stage" crumbs={crumbs("work", t("Findings"))} title={headline} lead={t("Every failing rule, worst first. Accept the fixes Meridian can prove, or open a rule to set one value.")}
        visual={<StageScore value={groups.data ? sureN : null} label={t("Records with a provable fix")} naLabel={t("n/a")} fieldLabel={t("Rules by fix confidence")}
          field={gl.slice(0, 40).map((g) => ({ id: g.check_id, label: `${g.check_id}: ${g.message ?? ""}`.trim(), tone: g.proposed === 0 ? "stop" : (g.suggestion_share ?? 0) >= 0.95 ? "go" : "watch" }))} />}
        actions={<><RoleNote may={mayPropose} action="propose" /><Button variant="primary" size="xl" disabled={!mayPropose || !top || act.isPending} title={!mayPropose ? roleReason("propose") : top ? t("Accept the suggested value on rule {rule}", { rule: top.check_id }) : t("No rule reaches 95%")} onClick={() => top && setAsk({ kind: "accept", rules: [top] })}>{top ? t("Accept suggestion for {n}", { n: whole(top.proposed) }) : t("No suggestion to accept")}</Button></>} />
      <AletheiaInline variant="strip" title={t("Aletheia readout")} scope={t("Scoped to findings")} question={null} empty={t("There is nothing to explain yet. Run a score first.")} evidenceLabel={t("Evidence")}
        answer={groups.data ? [t("{r} rules have a suggested value on 95% or more of their records.", { r: sureRules.length }), t("{r} rules have no proposed fix.", { r: gl.filter((g) => g.proposed === 0).length })] : []}
        evidence={sureRules.slice(0, 3).map((g) => ({ id: g.check_id, label: g.check_id }))}
        actions={[{ id: "chat", label: t("Ask Aletheia more"), onClick: () => chat.setOpen(true), title: t("Open the chat scoped to findings") }]}
        askLabel={t("Ask about findings")} askPlaceholder={t("Ask about findings")} askButton={t("Ask")} onAsk={(q2) => void chat.ask(q2)} />
      <div className="mx-col">
        <DGrid>
          <Card title={t("Fix confidence")} sub={t("Failing records with a proposed value, by how many of a rule's records agree on it")}>
            {proposedAll === 0 ? <EmptyState heading={t("No proposed fixes")} body={t("No rule has a proposed value yet.")} /> : (
              <>
                <ul className="mx-hist" aria-label={t("Fix confidence")}>
                  {BANDS.map(([lo, hi], i) => (
                    <li key={lo} data-sure={i === BANDS.length - 1 ? "" : undefined} title={t("{n} records in rules at {lo}% to {hi}%", { n: whole(bandN[i]), lo: Math.round(lo * 100), hi: Math.min(100, Math.round(hi * 100)) })}>
                      <span className="mx-hist-bar" style={{ blockSize: `${Math.max(2, (bandN[i] / topBand) * 100)}%` }} />
                      <span className="mx-hist-n">{whole(bandN[i])}</span>
                      <span className="mx-hist-l">{`${Math.round(lo * 100)}-${Math.min(100, Math.round(hi * 100))}%`}</span>
                    </li>
                  ))}
                </ul>
                <Button variant="secondary" disabled={!mayPropose || sureN === 0 || act.isPending} title={!mayPropose ? roleReason("propose") : sureN === 0 ? t("No rule reaches 95%") : t("Accept the suggested value on every rule where 95% or more of the records agree")} onClick={() => setAsk({ kind: "bulk", rules: sureRules })}>{t("Accept {n} at 95% or higher", { n: whole(sureN) })}</Button>
              </>
            )}
          </Card>
          <Card title={t("Rules by records to fix")} sub={t("The twelve rules with the most failing records. Darker means more records.")}>
            {biggest.length === 0 ? <EmptyState heading={t("No failing rules")} body={t("No rule has a failing record under these filters.")} /> : (
              <FailHeat ariaLabel={t("Failing and proposed records by rule")} none="0" columns={[{ key: "records", label: t("Failing") }, { key: "proposed", label: t("With a fix") }]}
                rows={biggest.map((g) => ({ id: g.check_id, head: <FieldChip code={g.check_id} description={g.message ?? labelText(g.module)} />, cells: { records: g.records, proposed: g.proposed } }))} />
            )}
          </Card>
          <Card title={t("Batch packages")} sub={t("Fixes grouped for a load file")}>
            <Gate q={batches} label={t("Loading the batches")}>
              {(b) => b.items.length === 0 ? <EmptyState heading={t("No batches")} body={t("No batch has been made from these findings yet.")} /> : (
                <ul className="mx-pkgs">
                  {b.items.slice(0, 5).map((x) => (
                    <li key={x.id}>
                      <span className="mx-pkg-n">{x.name}</span>
                      <span className="mx-pkg-s" data-status={x.status}>{({ draft: t("Draft"), approved: t("Approved"), awaiting_load: t("Awaiting load"), exported: t("Exported") } as Record<string, string>)[x.status] ?? x.status}</span>
                      <span className="mx-pkg-c">{t("{n} fixes, {a} sure", { n: whole(x.items), a: whole(x.auto_approvable) })}</span>
                      <PackageActions id={x.id} name={x.name} status={x.status} />
                      <Button variant="secondary" disabled={!mayApprove || x.status !== "draft" || x.auto_approvable === 0 || sure.isPending} title={!mayApprove ? roleReason("approve") : x.status !== "draft" ? t("Only a draft batch can be accepted") : t("Accept the proposals Meridian is sure of in this batch")} onClick={() => sure.mutate(x.id)}>{t("Accept sure fixes")}</Button>
                    </li>
                  ))}
                </ul>
              )}
            </Gate>
            <Button variant="ghost" href="/load" title={t("Open the load desk")}>{t("Open the load desk")}</Button>
          </Card>
          <ByCountryCard module={module || undefined} />
          <DAsk scope={t("findings")} />
        </DGrid>
        <Card title={t("Worklist grouped by rule")} sub={t("Pick rows to fix several rules at once")}>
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
                  { key: "rule", label: t("Rule"), sort: (r) => r.check_id, render: (r) => <span title={`${r.check_id} ${r.business_name ?? ""}`}><span className="mx-rule-id">{r.check_id}</span><span className="mx-rule-text">{r.business_name ?? ""}</span><SeverityPill sev={sevOf(r.severity)} label={sevLabel(r.severity)} />{r.advisory ? <AdvisoryChip /> : null}</span> },
                  { key: "field", label: t("Field"), sort: (r) => r.group?.field ?? "", render: (r) => r.group?.field ? <FieldChip code={r.group.field} description={fieldText(r.group.field, null)} /> : "" },
                  { key: "n", label: t("Failing rows"), align: "end", sort: (r) => r.affected_count, render: (r) => whole(r.affected_count) },
                  { key: "src", label: t("Fix source"), sort: (r) => r.group?.suggestion_basis ?? "", render: (r) => (r.group?.suggestion_basis ? BASIS[r.group.suggestion_basis] : t("None")) },
                  { key: "conf", label: t("Confidence"), align: "end", sort: (r) => r.group?.suggestion_share ?? -1, render: pct },
                  { key: "go", label: t("Act"), render: (r) => r.group ? (
                    <span className="mx-chips">
                      <Button variant="secondary" disabled={!mayPropose || r.group.proposed === 0 || act.isPending} title={!mayPropose ? roleReason("propose") : r.group.proposed === 0 ? t("Meridian has no suggested value for these records") : t("Accept Meridian's suggested value for every record of this rule")} onClick={() => setAsk({ kind: "accept", rules: [r.group as WorkGroup] })}>{t("Accept all")}</Button>
                      <Button variant="ghost" title={t("Open this rule to type one value for its records")} onClick={() => setOpen(r.id)}>{t("Set a value")}</Button>
                    </span>
                  ) : null },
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
                  <Button variant="secondary" disabled={!mayPropose || sel.group.proposed === 0 || act.isPending} title={!mayPropose ? roleReason("propose") : sel.group.proposed === 0 ? t("Meridian has no suggested value for these records") : t("Accept Meridian's suggested value for every record of this rule")} onClick={() => setAsk({ kind: "accept", rules: [sel.group as WorkGroup] })}>{t("Accept all {n}", { n: sel.group.proposed })}</Button>
                  {(() => {
                    const g = sel.group;
                    const sug = g.suggested_value ?? "";
                    const v = vals[g.check_id] ?? sug;
                    const same = !!sug && v === sug;
                    const why = !mayPropose ? roleReason("propose") : act.isPending ? t("A change is being saved") : !v.trim() ? t("Type a value to save it.") : undefined;
                    return (
                      <>
                        <Field label={t("Set one value for the blanks")} hint={groupHint(g)}>
                          <Input value={v} data-testid="group-value" placeholder={sug ? undefined : t("Type the correct value")} onChange={(e) => setVals({ ...vals, [g.check_id]: e.target.value })} />
                        </Field>
                        <Button variant="secondary" data-testid="group-set" disabled={!!why} title={why ?? (same ? t("Use Meridian's suggested value for every blank record of this rule") : t("Use the value you typed for every blank record of this rule"))} onClick={() => setAsk({ kind: "set", rules: [g], value: v })}>{same ? t("Accept suggestion") : t("Save value")}</Button>
                        {sug && !same ? <Button variant="ghost" title={t("Put Meridian's suggested value back in the box")} onClick={() => setVals({ ...vals, [g.check_id]: sug })}>{t("Reset to suggestion")}</Button> : null}
                      </>
                    );
                  })()}
                </div>
              </div>
            ) : <EmptyState heading={t("No group")} body={t("The work ledger has no group for this rule yet.")} />}
          </Card>
        ) : null}
        {sel ? <FindingDepth f={sel} /> : null}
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
