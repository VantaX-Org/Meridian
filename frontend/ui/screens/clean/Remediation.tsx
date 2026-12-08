"use client";

/**
 * Fix proposals (route /work/proposals): every waiting proposal with its basis, the safe, steward and blocked split,
 * batches, manual or auto per object and rule, team gaps, what was applied and the audit trail.
 */
import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import {
  approveProposal, DEFAULT_THRESHOLD, getAppliedCleaning, getCleanModes, getCleaningAudit, getCleaningSafety, getDedupCandidates, getProposals,
  getThresholdSuggestion, objectMode, putCleanMode, rejectProposal, thresholdOf, WAITING, type CleanModes, type CleanModeValue, type Proposal,
} from "@/lib/api/v2/cleaning";
import { getBatchPropagation, rescoreBatch, type BatchPropagation, type BatchRescore } from "@/lib/api/v2/batches";
import { getAutoBatches, getStewardGaps, getStewardTeam, postAllocate, postUndoAuto, type AutoBatch } from "@/lib/api/v2/steward-queue";
import { createBatchFromSimulation, errorText, getBatchDiff, listBatches, patchItem, type BatchSummary, type DiffRecord } from "@/lib/api/remediation";
import { postUndo } from "@/lib/api/v2/work";
import { roleReason, useCan } from "@/lib/permissions";
import { isDenied } from "@/lib/v2/denied";
import { relTime, whole } from "@/lib/v2/format";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { labelText, moduleText } from "@/lib/v2/labels";
import { useRuleText } from "@/lib/v2/sys-queries";
import {
  AletheiaInline, BarList, Button, Card, Confirm, DataTable, deltaOf, DeniedState, EmptyState, FieldChip, FieldChips, Input, ModeSwitch, PageHeader,
  ProposalChip, Select, StatTile, TabPanel, Tabs, UndoToast, useAletheia, useToast, type ModeLabels, type RejectReason,
} from "@/ui/kit";
import { useCrumbs } from "@/ui/screens/flow";
import { Gate, refreshV2, useQ } from "@/ui/screens/people/common";
import { changedFields } from "@/ui/screens/work/CleaningQueue";
import { day } from "@/ui/screens/work/shared";
import "@/ui/screens/work/clean.css";

type Tab = "proposals" | "batches" | "modes" | "team" | "applied" | "audit";

const modeLabels = (): ModeLabels => ({
  group: t("Cleaning mode for"), manual: t("Manual"), auto: t("Auto"),
  confirmTitle: t("Switch to Auto?"),
  confirmBody: t("In Auto the engine applies every fix its rules are sure about without a steward. Each batch can be undone from the Batches tab."),
  confirm: t("Switch to Auto"), cancel: t("Cancel"),
});
const reasons = (): RejectReason[] => [
  { id: "wrong", label: t("The proposed value is wrong") },
  { id: "correct", label: t("The current value is correct") },
  { id: "person", label: t("A person must check this") },
  { id: "other", label: t("Another reason") },
];
/** The threshold stored on the row itself (null when it inherits), re-sent on a mode change so the upsert keeps it. */
const ownThreshold = (m: CleanModes | undefined, module: string, ruleId?: string | null): number | null =>
  m?.modes.find((r) => r.module === module && (r.rule_id ?? null) === (ruleId ?? null))?.threshold ?? null;
const pct = (n: number | null | undefined) => (n === null || n === undefined ? null : t("{n} out of 100", { n: Math.round(n * 100) }));

export function Remediation() {
  useInterfaceLang();
  const fx = useFixture();
  const crumbs = useCrumbs();
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const chat = useAletheia();
  const ruleText = useRuleText();
  const [tab, setTab] = useState<Tab>("proposals");
  const [editing, setEditing] = useState<Record<string, string>>({});
  const [ask, setAsk] = useState(false);
  const [to, setTo] = useState("");
  const [diff, setDiff] = useState<{ id: string; name: string; records: DiffRecord[] } | null>(null);
  const [undo, setUndo] = useState<{ id: string; name: string; n: number } | null>(null);
  const [toastUndo, setToastUndo] = useState<{ message: string; run: () => void } | null>(null);
  const [also, setAlso] = useState<{ name: string; p: BatchPropagation } | null>(null);
  const [rescored, setRescored] = useState<{ name: string; r: BatchRescore } | null>(null);
  const [typedTh, setTypedTh] = useState<Record<string, string>>({});

  const props = useQ(["rem-proposals"], () => getProposals({ status: WAITING }));
  const safety = useQ(["rem-safety"], getCleaningSafety);
  const dedup = useQ(["rem-dedup"], getDedupCandidates);
  const modes = useQ(["rem-modes"], getCleanModes);
  const suggestion = useQ(["rem-threshold-suggestion"], getThresholdSuggestion, tab === "modes");
  const batches = useQ(["rem-batches"], listBatches, tab === "batches");
  const auto = useQ(["rem-auto"], () => getAutoBatches(), tab === "batches");
  const gaps = useQ(["rem-gaps"], getStewardGaps, tab === "team");
  const team = useQ(["rem-team"], getStewardTeam, tab === "team");
  const applied = useQ(["rem-applied"], getAppliedCleaning, tab === "applied");
  const audit = useQ(["rem-audit"], getCleaningAudit, tab === "audit");

  useEffect(() => { if (!toastUndo) return; const h = window.setTimeout(() => setToastUndo(null), 8000); return () => window.clearTimeout(h); }, [toastUndo]);

  const done = (msg: string) => { toast(msg, "good"); void refreshV2(qc); };
  const fail = (e: unknown) => toast(errorText(e), "bad");
  const accept = useMutation({
    mutationFn: (v: { p: Proposal; override?: Record<string, string> }) => approveProposal(v.p.id, v.override),
    onSuccess: () => done(t("Fix accepted.")), onError: fail,
  });
  const reject = useMutation({ mutationFn: (v: { p: Proposal; reason: string }) => rejectProposal(v.p.id, v.reason), onSuccess: () => done(t("Fix rejected.")), onError: fail });
  const acceptSafe = useMutation({
    mutationFn: async () => {
      const ok = new Set((safety.data?.items ?? []).filter((i) => i.verdict === "safe").map((i) => i.id));
      const rows = (props.data?.items ?? []).filter((p) => ok.has(p.id));
      for (const p of rows) await approveProposal(p.id);
      return rows.length;
    },
    onSuccess: (n) => { setAsk(false); done(t("{n} suggestions accepted.", { n })); }, onError: fail,
  });
  const setMode = useMutation({
    mutationFn: (v: { module: string; mode: CleanModeValue; prev: CleanModeValue }) => putCleanMode(v.module, v.mode, undefined, ownThreshold(modes.data, v.module)),
    onSuccess: (_r, v) => { done(t("{object} is now {mode}", { object: labelText(v.module), mode: v.mode === "auto" ? t("Auto") : t("Manual") })); setToastUndo({ message: t("Mode changed"), run: () => void putCleanMode(v.module, v.prev, undefined, ownThreshold(modes.data, v.module)).then(() => refreshV2(qc)) }); },
    onError: fail,
  });
  const setThreshold = useMutation({
    mutationFn: (v: { module: string; rule: string | null; mode: CleanModeValue; value: number }) => putCleanMode(v.module, v.mode, v.rule ?? undefined, v.value),
    onSuccess: (_r, v) => { setTypedTh((s) => { const n = { ...s }; delete n[`${v.module}|${v.rule ?? ""}`]; return n; }); done(t("Auto-accept threshold set to {n} out of 100", { n: Math.round(v.value * 100) })); },
    onError: fail,
  });
  const showAlso = useMutation({ mutationFn: (b: BatchSummary) => getBatchPropagation(b.id).then((p) => ({ name: b.name, p })), onSuccess: setAlso, onError: fail });
  const rescore = useMutation({ mutationFn: (b: BatchSummary) => rescoreBatch(b.id).then((r) => ({ name: b.name, r })), onSuccess: (v) => { setRescored(v); void refreshV2(qc); }, onError: fail });
  const alloc = useMutation({ mutationFn: (v: { ids: string[]; to: string }) => postAllocate(v.ids, v.to), onSuccess: (r) => done(t("{n} fixes allocated", { n: r.allocated })), onError: fail });
  const undoAuto = useMutation({ mutationFn: (id: string) => postUndoAuto(id), onSuccess: (r) => { setUndo(null); done(t("{n} fixes put back", { n: r.undone })); }, onError: (e) => { setUndo(null); fail(e); } });
  const openDiff = useMutation({ mutationFn: (b: BatchSummary) => getBatchDiff(b.id).then((d) => ({ id: b.id, name: b.name, records: d.records })), onSuccess: setDiff, onError: fail });
  const patch = useMutation({ mutationFn: (v: { batch: string; item: string; value: string }) => patchItem(v.batch, v.item, v.value), onSuccess: () => done(t("Value saved.")), onError: fail });
  const rollback = useMutation({ mutationFn: (id: string) => postUndo(id), onSuccess: () => done(t("Put back.")), onError: fail });
  const fromSim = useMutation({
    mutationFn: () => createBatchFromSimulation(t("Batch from simulation"), new URLSearchParams(window.location.search).get("simulation") ?? ""),
    onSuccess: (b) => done(t("Batch created with {n} fixes.", { n: b.items })), onError: fail,
  });

  if (isDenied(props.error) || isDenied(safety.error)) return <DeniedState />;

  const items = props.data?.items ?? [];
  const tot = safety.data?.totals;
  const safeN = tot?.safe ?? 0, blockedN = tot?.reject ?? 0, stewardN = Math.max(0, items.length - safeN - blockedN);
  const confident = items.filter((p) => (p.confidence ?? 0) >= thresholdOf(modes.data, p.object_type, p.rule_id)).length;

  return (
    <div className="mx-clean">
      <PageHeader crumbs={crumbs("work", t("Fix proposals"))} title={t("Fix proposals")}
        context={props.data ? t("{n} waiting", { n: whole(props.data.total) }) : undefined}
        actions={<>
          <Button variant="primary" disabled={!can("approve") || safeN === 0 || acceptSafe.isPending} title={can("approve") ? t("Accept every suggestion SAP's own checks passed") : roleReason("approve")} onClick={() => setAsk(true)}>{t("Accept suggestion for {n}", { n: whole(safeN) })}</Button>
          <Button href={withFixture("/approvals?view=stewardship", fx)} title={t("Open stewardship to route the held fixes")}>{t("Send {n} to stewards", { n: whole(stewardN) })}</Button>
        </>} />

      <div className="mx-tiles">
        <StatTile label={t("Safe to accept")} value={whole(safeN)} />
        <StatTile label={t("Needs a steward")} value={whole(stewardN)} />
        <StatTile label={t("Blocked by SAP checks")} value={whole(blockedN)} />
        <StatTile label={t("Confident")} value={whole(confident)} />
      </div>
      {items.length ? <BarList label={t("Where the waiting proposals go")} items={[
        { id: "safe", label: t("Safe"), value: safeN, display: whole(safeN) },
        { id: "steward", label: t("Steward"), value: stewardN, display: whole(stewardN) },
        { id: "blocked", label: t("Blocked"), value: blockedN, display: whole(blockedN) },
      ]} /> : null}

      <AletheiaInline variant="strip" title={t("Aletheia")} scope={t("Scoped to fix proposals")} question={null}
        answer={items.length ? [t("{a} of {b} waiting fixes passed the SAP dictionary check and can be accepted together.", { a: whole(safeN), b: whole(items.length) })] : []}
        empty={t("No proposals are waiting.")} evidenceLabel={t("Evidence")}
        evidence={tot ? [{ id: "E1", label: t("E1 checked {n} values against the ABAP Dictionary", { n: whole(tot.checked) }) }] : []}
        actions={[{ id: "why", label: t("Why these"), title: t("Ask Aletheia how the proposals were chosen"), onClick: () => void chat.ask(t("How were the waiting fix proposals chosen?")) }]}
        askLabel={t("Ask Aletheia")} askPlaceholder={t("Ask about the proposals")} askButton={t("Ask")} onAsk={(q) => void chat.ask(q)} />

      <Tabs idBase="rem" label={t("Proposal views")} value={tab} onChange={(v) => setTab(v as Tab)} items={[
        { id: "proposals", label: t("Proposals"), badge: props.data ? String(props.data.total) : undefined },
        { id: "batches", label: t("Batches") }, { id: "modes", label: t("Modes") },
        { id: "team", label: t("Team and gaps") }, { id: "applied", label: t("Applied") }, { id: "audit", label: t("Audit") },
      ]} />
      <TabPanel idBase="rem" value={tab}>
        {tab === "proposals" ? (
          <div className="mx-col">
            <Gate q={props} label={t("Loading the proposals")}>
              {(d) => d.items.length === 0 ? <EmptyState heading={t("Nothing waits")} body={t("Every proposal has been decided. A new run brings more.")} /> : (
                <DataTable<Proposal> label={t("Waiting proposals")} rows={d.items} rowKey={(p) => p.id} height={420}
                  columns={[
                    { key: "rule", label: t("Rule"), render: (p) => (p.rule_id ? <FieldChip code={p.rule_id} description={ruleText(p.rule_id)} /> : t("Cleaning")) },
                    { key: "obj", label: t("Object"), render: (p) => <FieldChip code={p.object_type} description={moduleText(p.object_type)} /> },
                    { key: "rec", label: t("Record"), render: (p) => p.record_key },
                    { key: "fix", label: t("Proposed fix"), render: (p) => {
                      const ch = changedFields(p);
                      const [field, value] = ch[0] ?? ["", ""];
                      const cur = String((p.record_data_before ?? {})[field] ?? "") || t("Blank");
                      const typed = editing[p.id];
                      return (
                        <span className="mx-col">
                          <ProposalChip current={cur} proposed={typed ?? value} confidence={pct(p.confidence)} reasons={reasons()}
                            evidence={{ source: p.rule_id, confidence: p.confidence, reason: field ? `${field}` : null, records: [p.record_key] }}
                            onAccept={() => accept.mutate({ p, override: typed !== undefined && typed !== value ? { [field]: typed } : undefined })}
                            onReject={(r) => reject.mutate({ p, reason: r })}
                            onEdit={() => setEditing((e) => ({ ...e, [p.id]: value }))} />
                          {typed !== undefined ? <Input aria-label={t("Edit the proposed value")} value={typed} onChange={(e) => setEditing((s) => ({ ...s, [p.id]: e.target.value }))} /> : null}
                          <span className="mx-muted">{t("Basis: {rule}", { rule: p.rule_id ? ruleText(p.rule_id) : t("a cleaning rule") })}</span>
                        </span>
                      );
                    } },
                  ]} />
              )}
            </Gate>
            <Gate q={dedup} label={t("Loading duplicates")}>
              {(d) => d.items.length === 0 ? null : (
                <DataTable label={t("Possible duplicates")} rows={d.items.slice(0, 10)} rowKey={(c) => c.id}
                  columns={[
                    { key: "obj", label: t("Object"), render: (c) => <FieldChip code={c.object_type} description={moduleText(c.object_type)} /> },
                    { key: "a", label: t("Record A"), render: (c) => c.record_key_a },
                    { key: "b", label: t("Record B"), render: (c) => c.record_key_b },
                    { key: "s", label: t("Match"), align: "end", render: (c) => `${Math.round(c.match_score)}%` },
                  ]} />
              )}
            </Gate>
          </div>
        ) : null}
        {tab === "batches" ? (
          <div className="mx-col">
            <div className="mx-links">
              <Button disabled={fromSim.isPending} title={t("Make a draft batch from the simulation named in the address")} onClick={() => fromSim.mutate()}>{t("New batch from simulation")}</Button>
            </div>
            <Gate q={batches} label={t("Loading the batches")}>
              {(d) => d.items.length === 0 ? <EmptyState heading={t("No batches")} body={t("Send proposals to a batch to review them as a set.")} /> : (
                <DataTable<BatchSummary> label={t("Fix batches")} rows={d.items} rowKey={(b) => b.id}
                  columns={[
                    { key: "n", label: t("Batch"), render: (b) => b.name },
                    { key: "s", label: t("Status"), render: (b) => b.status },
                    { key: "i", label: t("Fixes"), align: "end", render: (b) => whole(b.with_proposal) },
                    { key: "a", label: "", render: (b) => (
                      <span className="mx-chips">
                        <Button title={t("Show every record this batch would change")} onClick={() => openDiff.mutate(b)}>{t("Review diff")}</Button>
                        <Button variant="ghost" disabled={showAlso.isPending} title={t("Show the other extensions and confirmed duplicates with the same defect")} onClick={() => showAlso.mutate(b)}>{t("Also applies")}</Button>
                        <Button variant="ghost" disabled={b.status === "draft" || !can("apply") || rescore.isPending}
                          title={!can("apply") ? roleReason("apply") : b.status === "draft" ? t("Approve the batch first") : t("Score only the changed records again with the rules their fixes touch")}
                          onClick={() => rescore.mutate(b)}>{t("Re-score")}</Button>
                      </span>
                    ) },
                  ]} />
              )}
            </Gate>
            {also ? (
              <Card title={t("Also applies to {n} extensions / {d} duplicates", { n: whole(also.p.extensions), d: whole(also.p.duplicates) })}
                sub={t("Approving {name} queues these as linked fixes for the maker-checker.", { name: also.name })}
                action={<Button variant="ghost" title={t("Close the list")} onClick={() => setAlso(null)}>{t("Close")}</Button>}>
                {also.p.items.length === 0 ? <p className="mx-muted">{t("No other extension or duplicate has the same defect.")}</p> : (
                  <DataTable label={t("Linked fixes")} rows={also.p.items} rowKey={(i) => `${i.parent_item_id}|${i.record_key}|${i.field ?? ""}`}
                    columns={[
                      { key: "r", label: t("Record"), render: (i) => i.record_key },
                      { key: "f", label: t("Field"), render: (i) => (i.field ? <FieldChip code={i.field} description={ruleText(i.check_id)} /> : i.check_id) },
                      { key: "v", label: t("Proposed value"), render: (i) => i.proposed_value ?? t("Blank") },
                      { key: "w", label: t("Via"), render: (i) => (i.via === "duplicate" ? t("Confirmed duplicate") : t("Extension")) },
                    ]} />
                )}
              </Card>
            ) : null}
            {rescored ? (
              <Card title={t("Re-score of {name}", { name: rescored.name })} sub={t("Provisional until next extract")}
                action={<Button variant="ghost" title={t("Close the re-score")} onClick={() => setRescored(null)}>{t("Close")}</Button>}>
                <div className="mx-tiles" data-testid="rescore">
                  {rescored.r.modules.map((m) => m.unscored ? (
                    <StatTile key={m.module} label={moduleText(m.module)} value={t("Not scored yet")} />
                  ) : (
                    <StatTile key={m.module} label={moduleText(m.module)} value={m.after == null ? t("Blank") : m.after.toFixed(1)}
                      delta={m.delta?.score == null ? null : deltaOf(m.delta.score, t("{d} points from {b}", { d: m.delta.score.toFixed(1), b: m.before == null ? t("Blank") : m.before.toFixed(1) }))}
                      note={t("{r} resolved, {s} still failing, {n} rules run", { r: whole(m.resolved), s: whole(m.still_failing ?? 0), n: whole(m.rules_run.length) })} />
                  ))}
                </div>
              </Card>
            ) : null}
            {diff ? (
              <Card title={t("Diff of {name}", { name: diff.name })} action={<Button variant="ghost" title={t("Close the diff")} onClick={() => setDiff(null)}>{t("Close")}</Button>}>
                <DataTable<DiffRecord> label={t("Batch diff")} rows={diff.records} rowKey={(r) => `${r.table}|${r.record_key}`}
                  columns={[
                    { key: "r", label: t("Record"), render: (r) => r.record_key },
                    { key: "c", label: t("Change"), render: (r) => r.changes.map((c) => (
                      <span key={c.field} className="mx-col"><FieldChip code={c.field} description={c.rule} /><span>{c.before ?? t("Blank")} {t("to")} {c.after}</span></span>
                    )) },
                    { key: "e", label: "", render: (r) => <Button variant="ghost" disabled={patch.isPending || !r.changes[0]} title={t("Keep the proposed value as it is")} onClick={() => patch.mutate({ batch: diff.id, item: r.record_key, value: r.changes[0].after })}>{t("Confirm value")}</Button> },
                  ]} />
              </Card>
            ) : null}
            <Gate q={auto} label={t("Loading the auto batches")}>
              {(d) => d.batches.length === 0 ? null : (
                <DataTable<AutoBatch> label={t("Auto batches")} rows={d.batches} rowKey={(b) => b.id}
                  columns={[
                    { key: "n", label: t("Batch"), render: (b) => b.name ?? b.id },
                    { key: "m", label: t("Objects"), render: (b) => <FieldChips items={b.modules.map((m) => ({ code: m, description: moduleText(m) }))} /> },
                    { key: "w", label: t("Made"), render: (b) => (b.created_at ? relTime(b.created_at) : "") },
                    { key: "x", label: t("Applied by auto"), align: "end", render: (b) => whole(b.auto_accepted) },
                    { key: "u", label: "", render: (b) => b.status !== "draft" || b.auto_accepted === 0 ? t("Nothing to undo") : (
                      <Button disabled={!can("approve")} title={can("approve") ? t("Put back every value auto wrote in this batch") : roleReason("approve")} onClick={() => setUndo({ id: b.id, name: b.name ?? b.id, n: b.auto_accepted })}>{t("Undo auto")}</Button>
                    ) },
                  ]} />
              )}
            </Gate>
          </div>
        ) : null}
        {tab === "modes" ? (
          <Gate q={modes} label={t("Loading modes")}>
            {(m) => (
              <div className="mx-col">
              {suggestion.data ? (
                <p className="mx-muted" data-testid="threshold-suggestion">
                  {suggestion.data.calibrated
                    ? t("Suggested auto-accept threshold: {n} out of 100, from {k} of {total} steward decisions kept.", { n: Math.round(suggestion.data.threshold * 100), k: whole(suggestion.data.kept ?? 0), total: whole(suggestion.data.n) })
                    : t("Suggested auto-accept threshold: {n} out of 100. Too few steward decisions to calibrate yet, so this is the default.", { n: Math.round(suggestion.data.threshold * 100) })}
                </p>
              ) : null}
              <DataTable<{ module: string; rule: string | null }> label={t("Cleaning mode by object and rule")}
                rows={[...new Set([...m.modes.map((r) => r.module), "material_master", "business_partner", "sd_customer_master"])].flatMap((module) => [
                  { module, rule: null as string | null }, ...m.modes.filter((r) => r.module === module && r.rule_id).map((r) => ({ module, rule: r.rule_id })),
                ])}
                rowKey={(r) => `${r.module}|${r.rule ?? ""}`}
                columns={[
                  { key: "o", label: t("Object"), render: (r) => <FieldChip code={r.module} description={moduleText(r.module)} /> },
                  { key: "r", label: t("Rule"), render: (r) => (r.rule ? <FieldChip code={r.rule} description={ruleText(r.rule)} /> : t("Whole object")) },
                  { key: "m", label: t("Mode"), render: (r) => {
                    const cur = r.rule ? (m.modes.find((x) => x.module === r.module && x.rule_id === r.rule)?.mode ?? objectMode(m, r.module)) : objectMode(m, r.module);
                    return <ModeSwitch object={r.rule ?? labelText(r.module)} mode={cur} labels={modeLabels()}
                      onChange={(next) => (r.rule ? void putCleanMode(r.module, next, r.rule, ownThreshold(m, r.module, r.rule)).then(() => done(t("{rule} is now {mode}", { rule: r.rule!, mode: next === "auto" ? t("Auto") : t("Manual") }))).catch(fail) : setMode.mutate({ module: r.module, mode: next, prev: cur }))} />;
                  } },
                  { key: "t", label: t("Auto-accept threshold"), render: (r) => {
                    const k = `${r.module}|${r.rule ?? ""}`;
                    const cur = r.rule ? (m.modes.find((x) => x.module === r.module && x.rule_id === r.rule)?.mode ?? objectMode(m, r.module)) : objectMode(m, r.module);
                    const eff = Math.round(thresholdOf(m, r.module, r.rule) * 100);
                    const typed = typedTh[k] ?? String(eff);
                    const n = Number(typed);
                    const bad = typed.trim() === "" || !Number.isFinite(n) || n < 50 || n > 100;
                    const sug = suggestion.data?.threshold;
                    const off = !can("manage_settings") || setThreshold.isPending;
                    return (
                      <span className="mx-chips">
                        <Input aria-label={t("Auto-accept threshold for {object}", { object: r.rule ?? labelText(r.module) })} inputMode="numeric" value={typed}
                          placeholder={String(Math.round(DEFAULT_THRESHOLD * 100))} onChange={(e) => setTypedTh((s) => ({ ...s, [k]: e.target.value }))} />
                        <Button variant="ghost" disabled={off || bad || n === eff} title={off ? roleReason("manage_settings") : bad ? t("Give a number from 50 to 100") : t("Fixes at or above this confidence go into the auto batch")}
                          onClick={() => setThreshold.mutate({ module: r.module, rule: r.rule, mode: cur, value: n / 100 })}>{t("Save")}</Button>
                        {sug != null && Math.round(sug * 100) !== eff ? (
                          <Button variant="ghost" disabled={off} title={off ? roleReason("manage_settings") : t("Use the threshold the steward decisions support")}
                            onClick={() => setThreshold.mutate({ module: r.module, rule: r.rule, mode: cur, value: sug })}>{t("Use suggested")}</Button>
                        ) : null}
                      </span>
                    );
                  } },
                ]} />
              </div>
            )}
          </Gate>
        ) : null}
        {tab === "team" ? (
          <div className="mx-col">
            <Gate q={gaps} label={t("Loading the gaps")}>
              {(g) => {
                const bad = g.objects.filter((o) => !o.has_steward || o.unrouted > 0);
                const who = team.data?.members ?? [];
                return bad.length === 0 ? <EmptyState heading={t("No gaps")} body={t("Every object has a steward and every held fix has an owner.")} /> : (
                  <DataTable<(typeof bad)[number]> label={t("Objects with a gap")} rows={bad} rowKey={(o) => o.module}
                    columns={[
                      { key: "o", label: t("Object"), render: (o) => <FieldChip code={o.module} description={moduleText(o.module)} /> },
                      { key: "g", label: t("Gap"), render: (o) => (o.has_steward ? t("Held fixes without an owner") : t("No steward assigned")) },
                      { key: "n", label: t("Without an owner"), align: "end", render: (o) => whole(o.unrouted) },
                      { key: "a", label: "", render: (o) => (
                        <span className="mx-chips">
                          <Select aria-label={t("Give them to")} value={to} onChange={(e) => setTo(e.target.value)} options={[{ value: "", label: t("Choose a person") }, ...who.map((u) => ({ value: u.id, label: u.name ?? u.email ?? u.id }))]} />
                          <Button disabled={!to || !can("apply") || alloc.isPending} title={can("apply") ? t("Allocate the unrouted fixes of this object to the chosen person") : roleReason("apply")}
                            onClick={() => alloc.mutate({ ids: items.filter((p) => p.object_type === o.module).map((p) => p.id), to })}>{o.has_steward ? t("Allocate") : t("Assign")}</Button>
                        </span>
                      ) },
                    ]} />
                );
              }}
            </Gate>
            <Gate q={team} label={t("Loading the team")}>
              {(p) => p.members.length === 0 ? null : <BarList label={t("Open fixes per person")} items={p.members.map((u) => ({ id: u.id, label: u.name ?? u.email ?? u.id, value: u.open_fixes, display: whole(u.open_fixes) }))} />}
            </Gate>
          </div>
        ) : null}
        {tab === "applied" ? (
          <Gate q={applied} label={t("Loading applied fixes")}>
            {(d) => d.items.length === 0 ? <EmptyState heading={t("Nothing applied yet")} body={t("Accepted fixes appear here once they are written.")} /> : (
              <DataTable label={t("Applied fixes")} rows={d.items} rowKey={(i) => i.id} height={360}
                columns={[
                  { key: "o", label: t("Object"), render: (i) => <FieldChip code={i.object_type} description={moduleText(i.object_type)} /> },
                  { key: "r", label: t("Record"), render: (i) => i.record_key },
                  { key: "w", label: t("Applied"), render: (i) => day(i.applied_at) },
                  { key: "b", label: "", render: (i) => <Button variant="ghost" disabled={!can("approve") || rollback.isPending} title={can("approve") ? t("Put the old value back") : roleReason("approve")} onClick={() => rollback.mutate(i.id)}>{t("Put back")}</Button> },
                ]} />
            )}
          </Gate>
        ) : null}
        {tab === "audit" ? (
          <Gate q={audit} label={t("Loading the audit")}>
            {(d) => d.items.length === 0 ? <EmptyState heading={t("No decisions yet")} body={t("Every accept, reject and put back is listed here.")} /> : (
              <DataTable label={t("Decision audit")} rows={d.items} rowKey={(a) => a.id} height={360}
                columns={[
                  { key: "w", label: t("When"), render: (a) => relTime(a.created_at) },
                  { key: "a", label: t("Action"), render: (a) => a.action },
                  { key: "p", label: t("Person"), render: (a) => a.actor_name ?? "" },
                  { key: "r", label: t("Record"), render: (a) => a.record_key ?? "" },
                ]} />
            )}
          </Gate>
        ) : null}
      </TabPanel>
      {toastUndo ? <UndoToast message={toastUndo.message} actionLabel={t("Undo")} onAction={() => { toastUndo.run(); setToastUndo(null); }} /> : null}
      <Confirm open={ask} title={t("Accept {n} suggestions?", { n: safeN })} confirmLabel={t("Accept")} cancelLabel={t("Cancel")} onCancel={() => setAsk(false)} onConfirm={() => acceptSafe.mutate()}>
        <p>{t("Each one passed the SAP dictionary check. You can put them back from the Applied tab.")}</p>
      </Confirm>
      <Confirm open={undo !== null} title={t("Undo {n} fixes?", { n: undo?.n ?? 0 })} confirmLabel={t("Undo batch")} cancelLabel={t("Cancel")} danger onCancel={() => setUndo(null)} onConfirm={() => undo && undoAuto.mutate(undo.id)}>
        <p>{t("The values the engine wrote in {name} go back to what they were.", { name: undo?.name ?? "" })}</p>
      </Confirm>
    </div>
  );
}
