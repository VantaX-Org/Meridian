"use client";

/**
 * Steward queues (design D): who holds which held fix, which objects clean themselves, which have no steward, and the
 * auto batches that can be undone. Every figure comes from the cleansing queue, team, gaps and auto-batch endpoints;
 * what is visible to a person is decided server side by assignment.
 */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { acceptQueue, exportQueueXlsx } from "@/lib/api/v2/depth-d";
import { getCleanModes, objectMode, putCleanMode, type CleanModeValue } from "@/lib/api/v2/cleaning";
import { getAutoBatches, getStewardGaps, getStewardQueue, getStewardTeam, postAllocate, postUndoAuto, type QueueItem } from "@/lib/api/v2/steward-queue";
import { roleReason, useCan } from "@/lib/permissions";
import { relTime, whole } from "@/lib/v2/format";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { labelText, moduleText } from "@/lib/v2/labels";
import { useRuleText } from "@/lib/v2/sys-queries";
import { Button, Card, Confirm, DAsk, DGrid, DataTable, EmptyState, ExportMenu, Field, FieldChip, ModeSwitch, PageHeader, Select, useAletheiaScope, useToast, type ModeLabels } from "@/ui/kit";
import { useCrumbs } from "@/ui/screens/flow";
import { DecisionReviews } from "./DecisionReviews";
import { TeachQueue } from "./TeachQueue";
import { Gate, refreshV2, useQ } from "../people/common";
import "./queues.css";
import { useGateReviews } from "@/ui/screens/rules/gateQueries";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";

const BUCKETS = [2, 7, 14] as const;
const bucketOf = (iso: string | null) => {
  const d = iso ? (Date.now() - Date.parse(iso)) / 86400000 : 0;
  return d <= BUCKETS[0] ? 0 : d <= BUCKETS[1] ? 1 : d <= BUCKETS[2] ? 2 : 3;
};
const bucketLabels = () => [t("2 days or less"), t("3 to 7 days"), t("8 to 14 days"), t("Over 14 days")];

const modeLabels = (): ModeLabels => ({
  group: t("Cleaning mode for"), manual: t("Manual"), auto: t("Auto"),
  confirmTitle: t("Switch to Auto?"),
  confirmBody: t("In Auto the engine applies every fix its rules are sure about without a steward. Each batch can be undone from the Undo auto tab."),
  confirm: t("Switch to Auto"), cancel: t("Cancel"),
});

const csv = (rows: QueueItem[]) => ["record,rule,field,current,proposed,basis", ...rows.map((r) => [r.record_key, r.check_id, r.field ?? "", r.current_value ?? "", r.proposed_value ?? "", r.basis ?? ""].map((v) => `"${String(v).replace(/"/g, '""')}"`).join(","))].join("\n");

export function Queues() {
  useInterfaceLang();
  const crumbs = useCrumbs();
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const ruleText = useRuleText();
  const fx = useFixture();
  const gateOpen = useGateReviews().open;
  const [to, setTo] = useState("");
  const [ask, setAsk] = useState(false);
  const [undo, setUndo] = useState<{ id: string; name: string; n: number } | null>(null);
  const modes = useQ(["queues-modes"], getCleanModes);
  const mine = useQ(["queues", "mine"], () => getStewardQueue("mine"));
  const team = useQ(["queues", "team"], () => getStewardQueue("team"));
  const people = useQ(["queues-team"], getStewardTeam);
  const gaps = useQ(["queues-gaps"], getStewardGaps);
  const batches = useQ(["queues-batches"], () => getAutoBatches());
  const done = (m: string) => { toast(m, "good"); void refreshV2(qc); };
  const fail = () => toast(t("The change was not saved."), "bad");
  const setMode = useMutation({ mutationFn: (v: { module: string; mode: CleanModeValue }) => putCleanMode(v.module, v.mode), onSuccess: (_r, v) => done(t("{object} is now {mode}", { object: labelText(v.module), mode: v.mode === "auto" ? t("Auto") : t("Manual") })), onError: fail });
  const alloc = useMutation({ mutationFn: (v: { ids: string[]; to: string }) => postAllocate(v.ids, v.to), onSuccess: (r) => { setAsk(false); done(t("{n} fixes allocated", { n: r.allocated })); }, onError: fail });
  const accept = useMutation({ mutationFn: (ids?: string[]) => acceptQueue(ids), onSuccess: (r) => done(t("{n} suggested values accepted", { n: r.accepted })), onError: () => toast(t("Nothing was accepted. You cannot accept your own batch."), "bad") });
  const undoAuto = useMutation({ mutationFn: (id: string) => postUndoAuto(id), onSuccess: (r) => { setUndo(null); done(t("{n} fixes put back", { n: r.undone })); }, onError: () => { setUndo(null); fail(); } });

  const nMine = mine.data?.items.length ?? 0;
  const withValue = (mine.data?.items ?? []).filter((i) => i.proposed_value !== null).length;
  const teamItems = team.data?.items ?? [];
  const free = teamItems.filter((i) => !i.assigned_to);
  const ready = mine.data && team.data;
  const title = ready ? t("You hold {mine}. The team holds {team}, and {free} have no steward yet.", { mine: whole(nMine), team: whole(teamItems.length - free.length), free: whole(free.length) }) : t("Steward queues");

  useAletheiaScope({
    key: "queues", label: t("Asking about steward queues"),
    suggestions: [t("Which items have waited longest?"), t("Which objects have no steward?")],
    answer: (p) => {
      if (p === t("Which objects have no steward?")) {
        const bad = (gaps.data?.objects ?? []).filter((o) => !o.has_steward);
        return { text: bad.length ? t("{n} objects have no steward.", { n: bad.length }) : t("Every object has a steward."), evidence: bad.map((o) => labelText(o.module)) };
      }
      if (p === t("Which items have waited longest?")) {
        const old = [...teamItems].filter((i) => i.assigned_at).sort((a, b) => (a.assigned_at as string).localeCompare(b.assigned_at as string)).slice(0, 5);
        return { text: old.length ? t("The oldest held fix was assigned {when}.", { when: relTime(old[0].assigned_at as string) }) : t("No held fix has an assignment time."), evidence: old.map((i) => `${i.check_id} ${i.record_key}`) };
      }
      return null;
    },
  });

  // Team workload: one row per assignee, one segment per waiting-time bucket; unowned items form the last row.
  const rows = (() => {
    const m = new Map<string, number[]>();
    for (const i of teamItems) {
      const k = i.assigned_to ? i.assignee_email ?? i.assigned_to : "";
      const a = m.get(k) ?? [0, 0, 0, 0];
      a[bucketOf(i.assigned_at)] += 1;
      m.set(k, a);
    }
    return [...m.entries()].sort((a, b) => (a[0] === "" ? 1 : b[0] === "" ? -1 : b[1].reduce((x, y) => x + y) - a[1].reduce((x, y) => x + y)));
  })();
  const widest = Math.max(1, ...rows.map(([, a]) => a.reduce((x, y) => x + y)));

  const actions = (
    <>
      {[["mine", t("Mine")], ["team", t("Team")], ["allocate", t("Allocate")], ["gaps", t("Gaps")], ["undo", t("Undo auto")]].map(([id, label]) => (
        <Button key={id} variant="secondary" href={`#q-${id}`} title={t("Go to {section}", { section: label })}>{label}</Button>
      ))}
    </>
  );

  return (
    <>
      <PageHeader crumbs={crumbs("work", t("Steward queues"))} title={title} lead={t("Fixes the engine held back wait here for a steward. Objects you can see are the ones assigned to you.")} actions={actions} />
      <DGrid>
        <Card title={t("Clean mode by object")} sub={t("Auto applies the fixes its rules are sure about")}>
          <Gate q={modes} label={t("Loading modes")}>
            {(m) => m.modes.length === 0 ? <EmptyState heading={t("No object has its own clean mode")} body={t("Every object follows the default mode.")} /> : (
              <DataTable<{ module: string }>
                label={t("Cleaning mode by object")}
                rows={[...new Set(m.modes.map((r) => r.module))].map((module) => ({ module }))}
                rowKey={(r) => r.module}
                columns={[
                  { key: "obj", label: t("Object"), render: (r) => <FieldChip code={r.module} description={moduleText(r.module)} /> },
                  { key: "mode", label: t("Mode"), render: (r) => <ModeSwitch object={labelText(r.module)} mode={objectMode(m, r.module)} labels={modeLabels()} onChange={(next) => setMode.mutate({ module: r.module, mode: next })} /> },
                ]}
              />
            )}
          </Gate>
        </Card>
        <Card title={t("Team workload and age")} sub={t("Held fixes per person, by days waiting")}>
          <Gate q={team} label={t("Loading the queue")}>
            {() => rows.length === 0 ? <EmptyState heading={t("Nothing held")} body={t("No fixes wait in this view.")} /> : (
              <>
                <ul className="mx-qage" aria-label={t("Held fixes per person")}>
                  {rows.map(([who, a]) => {
                    const n = a.reduce((x, y) => x + y);
                    return (
                      <li key={who || "none"}>
                        <span>{who || t("No steward")}</span>
                        <span className="mx-qage-bar" role="img" aria-label={a.map((v, i) => `${bucketLabels()[i]}: ${v}`).join(", ")} style={{ width: `${(n / widest) * 100}%` }}>
                          {a.map((v, i) => (v ? <span key={i} data-b={i} style={{ flex: v }} title={`${bucketLabels()[i]}: ${v}`} /> : null))}
                        </span>
                        <span className="mx-num">{whole(n)}</span>
                      </li>
                    );
                  })}
                </ul>
                <ul className="mx-qage-key" aria-label={t("Days waiting")}>{bucketLabels().map((l, i) => <li key={l}><span className="mx-qage-bar" style={{ display: "inline-flex", width: "0.75rem", marginRight: "0.25rem" }}><span data-b={i} style={{ flex: 1 }} /></span>{l}</li>)}</ul>
              </>
            )}
          </Gate>
        </Card>
        <DAsk scope={t("steward queues")} />
      </DGrid>
      <DecisionReviews />
      <TeachQueue />
      <div id="q-mine" />
      <Card title={t("My queue")} sub={t("{n, plural, one {# fix} other {# fixes}} held for you", { n: nMine })}
        action={<span className="mx-chips">
          <Button variant="primary" disabled={withValue === 0 || accept.isPending || !can("approve")} title={can("approve") ? t("Accept every suggested value held for you. A batch you made yourself is skipped.") : roleReason("approve")} onClick={() => accept.mutate(undefined)}>{t("Accept {n} suggested values", { n: whole(withValue) })}</Button>
          <ExportMenu label={t("Export to Excel")} disabled={!mine.data?.items.length} tip={mine.data?.items.length ? undefined : t("Your queue is empty, so there is nothing to export.")} formats={[{ id: "xlsx", label: t("Excel workbook") }, { id: "csv", label: t("CSV file") }]} onExport={async (f) => { if (f === "xlsx") { await exportQueueXlsx("mine"); return; } const url = URL.createObjectURL(new Blob([csv(mine.data?.items ?? [])], { type: "text/csv" })); const a = document.createElement("a"); a.href = url; a.download = "steward-queue.csv"; a.click(); URL.revokeObjectURL(url); }} />
        </span>}>
        {gateOpen > 0 ? <p role="status">{t("{n, plural, one {# rule waits for your sample review} other {# rules wait for your sample review}}", { n: gateOpen })} <Button variant="ghost" href={withFixture("/rules?view=learned", fx)}>{t("Open the rules")}</Button></p> : null}
        <Gate q={mine} label={t("Loading the queue")}>
          {(d) => d.items.length === 0 ? <EmptyState heading={t("Nothing held")} body={t("No fixes wait in this view.")} /> : (
            <DataTable<QueueItem>
              label={t("My held fixes")} rows={d.items} rowKey={(i) => i.id} height={320}
              columns={[
                { key: "rec", label: t("Record"), render: (i) => i.record_key },
                { key: "rule", label: t("Rule"), sort: (i) => i.check_id, render: (i) => <FieldChip code={i.check_id} description={ruleText(i.check_id)} /> },
                { key: "why", label: t("Why it is held"), render: (i) => (i.mode === "manual" ? t("Manual mode: waits for a steward") : i.proposed_value === null ? t("No value to write") : t("Below the auto-apply bar")) },
                { key: "fix", label: t("Suggested value"), render: (i) => <span className="mx-col"><span>{`${i.current_value || t("Blank")} ${t("to")} ${i.proposed_value ?? t("n/a")}`}</span>{i.basis ? <span className="mx-muted">{i.basis}</span> : null}</span> },
                { key: "age", label: t("Waiting"), sort: (i) => i.assigned_at ?? "", render: (i) => (i.assigned_at ? relTime(i.assigned_at) : "") },
                { key: "decide", label: t("Decide"), render: (i) => <Button variant="secondary" disabled={i.proposed_value === null || accept.isPending || !can("approve")} title={i.proposed_value === null ? t("No value to write. Set one in Findings.") : can("approve") ? t("Accept the suggested value for this record") : roleReason("approve")} onClick={() => accept.mutate([i.id])}>{t("Accept")}</Button> },
              ]}
            />
          )}
        </Gate>
      </Card>
      <div className="mx-qlow">
        <Card title={t("Gaps: data types with no steward")}>
          <span id="q-gaps" /><span id="q-allocate" /><span id="q-team" />
          <Gate q={gaps} label={t("Loading the gaps")}>
            {(g) => {
              const bad = g.objects.filter((o) => !o.has_steward || o.unrouted > 0);
              return bad.length === 0 ? <EmptyState heading={t("No gaps")} body={t("Every object has a steward and every held fix has an owner.")} /> : (
                <div className="mx-col">
                  <DataTable<(typeof bad)[number]> label={t("Objects with a gap")} rows={bad} rowKey={(o) => o.module}
                    columns={[
                      { key: "obj", label: t("Object"), render: (o) => <FieldChip code={o.module} description={moduleText(o.module)} /> },
                      { key: "gap", label: t("Gap"), render: (o) => (o.has_steward ? t("Held fixes without an owner") : t("No steward assigned")) },
                      { key: "n", label: t("Without an owner"), align: "end", sort: (o) => o.unrouted, render: (o) => whole(o.unrouted) },
                    ]} />
                  {free.length > 0 ? (
                    <div className="mx-chips">
                      <Field label={t("Assign to")}>
                        <Select value={to} onChange={(e) => setTo(e.target.value)} options={[{ value: "", label: t("Choose a person") }, ...(people.data?.members ?? []).map((u) => ({ value: u.id, label: u.name ?? u.email ?? u.id }))]} />
                      </Field>
                      <Button variant="primary" title={can("apply") ? t("Give the unowned fixes to the chosen person") : roleReason("apply")} disabled={!to || alloc.isPending || !can("apply")} onClick={() => setAsk(true)}>{t("Allocate {n} items", { n: free.length })}</Button>
                    </div>
                  ) : null}
                </div>
              );
            }}
          </Gate>
        </Card>
        <Card title={t("Auto batches you can undo")}>
          <span id="q-undo" />
          <Gate q={batches} label={t("Loading the auto batches")}>
            {(d) => {
              const open = d.batches.filter((b) => b.status === "draft" && b.auto_accepted > 0);
              return open.length === 0 ? <EmptyState heading={t("No batches")} body={t("Auto mode has not applied a batch yet.")} /> : (
                <DataTable label={t("Auto batches")} rows={open} rowKey={(b) => b.id}
                  columns={[
                    { key: "name", label: t("Batch"), render: (b) => b.name ?? b.id },
                    { key: "when", label: t("Made"), sort: (b) => b.created_at ?? "", render: (b) => (b.created_at ? relTime(b.created_at) : "") },
                    { key: "n", label: t("Applied by auto"), align: "end", sort: (b) => b.auto_accepted, render: (b) => whole(b.auto_accepted) },
                    { key: "act", label: "", render: (b) => <Button variant="secondary" title={can("approve") ? t("Put back the values this batch wrote") : roleReason("approve")} disabled={undoAuto.isPending || !can("approve")} onClick={() => setUndo({ id: b.id, name: b.name ?? b.id, n: b.auto_accepted })}>{t("Undo")}</Button> },
                  ]} />
              );
            }}
          </Gate>
        </Card>
      </div>
      <Confirm open={ask} title={t("Allocate {n} fixes?", { n: free.length })} confirmLabel={t("Allocate")} cancelLabel={t("Cancel")} onCancel={() => setAsk(false)} onConfirm={() => alloc.mutate({ ids: free.map((i) => i.id), to })}>
        <p>{t("The person sees them in their Mine tab right away.")}</p>
      </Confirm>
      <Confirm open={undo !== null} title={t("Undo {n} fixes?", { n: undo?.n ?? 0 })} confirmLabel={t("Undo batch")} cancelLabel={t("Cancel")} danger onCancel={() => setUndo(null)} onConfirm={() => undo && undoAuto.mutate(undo.id)}>
        <p>{t("The values the engine wrote in {name} go back to what they were.", { name: undo?.name ?? "" })}</p>
      </Confirm>
    </>
  );
}
