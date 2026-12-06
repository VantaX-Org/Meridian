"use client";

import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getCleanModes, objectMode, putCleanMode, type CleanModeValue } from "@/lib/api/v2/cleaning";
import { getStewardGaps, getStewardQueue, getStewardTeam, postAllocate, postUndoAuto, type QueueItem } from "@/lib/api/v2/steward-queue";
import { relTime, whole } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { labelText } from "@/lib/v2/labels";
import { BarList, Button, Card, Confirm, DataTable, EmptyState, Field, ModeSwitch, Select, TabPanel, Tabs, UndoToast, useToast, type ModeLabels } from "@/ui/kit";
import { Gate, refreshV2, useQ } from "./common";
import { roleReason, useCan } from "@/lib/permissions";

type Tab = "mine" | "team" | "allocate" | "gaps" | "undo";

const modeLabels = (): ModeLabels => ({
  group: t("Cleaning mode for"), manual: t("Manual"), auto: t("Auto"),
  confirmTitle: t("Switch to Auto?"),
  confirmBody: t("In Auto the engine applies every fix its rules are sure about without a steward. Each batch can be undone from the Undo auto tab."),
  confirm: t("Switch to Auto"), cancel: t("Cancel"),
});

/** The reason a fix is held: the engine's basis when it gave one, else the mode that routed it here. */
const heldReason = (i: QueueItem) => i.basis ?? (i.mode === "manual" ? t("Manual mode: waits for a steward") : t("Below the auto-apply bar"));

/** Stewards at work: own and team queues, who holds what, objects without a steward, and auto batches that can be undone. */
export function StewardBoard() {
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const [tab, setTab] = useState<Tab>("mine");
  const [prev, setPrev] = useState<{ module: string; mode: CleanModeValue } | null>(null);
  const [undo, setUndo] = useState<{ id: string; name: string; n: number } | null>(null);
  const [to, setTo] = useState("");
  const [ask, setAsk] = useState(false);
  const modes = useQ(["steward-modes"], getCleanModes);
  const mine = useQ(["steward-q", "mine"], () => getStewardQueue("mine"));
  const team = useQ(["steward-q", "team"], () => getStewardQueue("team"), tab !== "mine");
  const people = useQ(["steward-team"], getStewardTeam, tab === "team" || tab === "allocate");
  const gaps = useQ(["steward-gaps"], getStewardGaps, tab === "gaps");
  const done = (msg: string) => { toast(msg, "good"); void refreshV2(qc); };
  const fail = () => toast(t("The change was not saved."), "bad");
  const setMode = useMutation({ mutationFn: (v: { module: string; mode: CleanModeValue }) => putCleanMode(v.module, v.mode), onSuccess: (_r, v) => done(t("{object} is now {mode}", { object: labelText(v.module), mode: v.mode === "auto" ? t("Auto") : t("Manual") })), onError: fail });
  const alloc = useMutation({ mutationFn: (v: { ids: string[]; to: string }) => postAllocate(v.ids, v.to), onSuccess: (r) => { setAsk(false); done(t("{n} fixes allocated", { n: r.allocated })); }, onError: fail });
  const undoAuto = useMutation({ mutationFn: (id: string) => postUndoAuto(id), onSuccess: (r) => { setUndo(null); done(t("{n} fixes put back", { n: r.undone })); }, onError: () => { setUndo(null); fail(); } });
  useEffect(() => { if (!prev) return; const h = window.setTimeout(() => setPrev(null), 8000); return () => window.clearTimeout(h); }, [prev]);

  const change = (module: string, mode: CleanModeValue) => {
    setPrev({ module, mode: objectMode(modes.data, module) });
    setMode.mutate({ module, mode });
  };
  const queueTable = (rows: QueueItem[], label: string) => rows.length === 0 ? (
    <EmptyState heading={t("Nothing held")} body={t("No fixes wait in this view.")} />
  ) : (
    <DataTable<QueueItem>
      label={label}
      rows={rows}
      rowKey={(i) => i.id}
      height={320}
      columns={[
        { key: "rule", label: t("Rule"), sort: (i) => i.check_id, render: (i) => i.check_id },
        { key: "obj", label: t("Object"), sort: (i) => i.module, render: (i) => labelText(i.module) },
        { key: "rec", label: t("Record"), render: (i) => i.record_key },
        { key: "field", label: t("Field"), sort: (i) => i.field ?? "", render: (i) => i.field ?? "" },
        { key: "fix", label: t("Proposed"), render: (i) => `${i.current_value || t("Blank")} ${t("to")} ${i.proposed_value ?? t("n/a")}` },
        { key: "why", label: t("Held because"), render: heldReason },
        { key: "age", label: t("Age"), sort: (i) => i.assigned_at ?? "", render: (i) => (i.assigned_at ? relTime(i.assigned_at) : "") },
      ]}
    />
  );
  const batches = (items: QueueItem[]) => {
    const m = new Map<string, { id: string; name: string; n: number }>();
    for (const i of items) if (i.batch_id) m.set(i.batch_id, { id: i.batch_id, name: i.batch_name ?? i.batch_id, n: (m.get(i.batch_id)?.n ?? 0) + 1 });
    return [...m.values()];
  };

  return (
    <Card title={t("Stewards at work")} sub={t("Who holds which fix, and which objects clean themselves")}>
      <div className="mx-col">
        <Gate q={modes} label={t("Loading modes")}>
          {(m) => (
            <DataTable<{ module: string }>
              label={t("Cleaning mode by object")}
              rows={[...new Set([...m.modes.map((r) => r.module), "material_master", "business_partner", "sd_customer_master"])].map((module) => ({ module }))}
              rowKey={(r) => r.module}
              columns={[
                { key: "obj", label: t("Object"), render: (r) => labelText(r.module) },
                { key: "mode", label: t("Mode"), render: (r) => <ModeSwitch object={labelText(r.module)} mode={objectMode(m, r.module)} labels={modeLabels()} onChange={(next) => change(r.module, next)} /> },
              ]}
            />
          )}
        </Gate>
        {prev ? <UndoToast message={t("Mode changed")} actionLabel={t("Undo")} onAction={() => { setMode.mutate({ module: prev.module, mode: prev.mode }); setPrev(null); }} /> : null}
        <Tabs idBase="steward" label={t("Steward views")} value={tab} onChange={(v) => setTab(v as Tab)} items={[
          { id: "mine", label: t("Mine"), badge: mine.data ? String(mine.data.items.length) : undefined },
          { id: "team", label: t("Team") },
          { id: "allocate", label: t("Allocate") },
          { id: "gaps", label: t("Gaps") },
          { id: "undo", label: t("Undo auto") },
        ]} />
        <TabPanel idBase="steward" value={tab}>
          {tab === "mine" ? <Gate q={mine} label={t("Loading the queue")}>{(d) => queueTable(d.items, t("My held fixes"))}</Gate> : null}
          {tab === "team" ? (
            <div className="mx-col">
              <Gate q={people} label={t("Loading the team")}>
                {(p) => p.members.length === 0 ? <EmptyState heading={t("No team")} body={t("Nobody reports to you yet.")} /> : (
                  <BarList label={t("Open fixes per person")} items={p.members.map((u) => ({ id: u.id, label: u.name ?? u.email ?? u.id, value: u.open_fixes, display: whole(u.open_fixes) }))} />
                )}
              </Gate>
              <Gate q={team} label={t("Loading the queue")}>{(d) => queueTable(d.items, t("Team held fixes"))}</Gate>
            </div>
          ) : null}
          {tab === "allocate" ? (
            <Gate q={team} label={t("Loading the queue")}>
              {(d) => {
                const free = d.items.filter((i) => !i.assigned_to);
                const who = people.data?.members ?? [];
                return free.length === 0 ? <EmptyState heading={t("Everything has an owner")} body={t("No held fix waits without a steward.")} /> : (
                  <div className="mx-col">
                    {queueTable(free, t("Fixes without an owner"))}
                    <div className="mx-chips">
                      <Field label={t("Give them to")}>
                        <Select value={to} onChange={(e) => setTo(e.target.value)} options={[{ value: "", label: t("Choose a person") }, ...who.map((u) => ({ value: u.id, label: u.name ?? u.email ?? u.id }))]} />
                      </Field>
                      <Button title={can("apply") ? undefined : roleReason("apply")} variant="primary" disabled={!to || alloc.isPending || !can("apply")} onClick={() => setAsk(true)}>{t("Allocate {n} fixes", { n: free.length })}</Button>
                    </div>
                    <Confirm open={ask} title={t("Allocate {n} fixes?", { n: free.length })} confirmLabel={t("Allocate")} cancelLabel={t("Cancel")} onCancel={() => setAsk(false)} onConfirm={() => alloc.mutate({ ids: free.map((i) => i.id), to })}>
                      <p>{t("The person sees them in their Mine tab right away.")}</p>
                    </Confirm>
                  </div>
                );
              }}
            </Gate>
          ) : null}
          {tab === "gaps" ? (
            <Gate q={gaps} label={t("Loading the gaps")}>
              {(g) => {
                const bad = g.objects.filter((o) => !o.has_steward || o.unrouted > 0);
                return bad.length === 0 ? <EmptyState heading={t("No gaps")} body={t("Every object has a steward and every held fix has an owner.")} /> : (
                  <DataTable<(typeof bad)[number]>
                    label={t("Objects with a gap")}
                    rows={bad}
                    rowKey={(o) => o.module}
                    columns={[
                      { key: "obj", label: t("Object"), render: (o) => labelText(o.module) },
                      { key: "mode", label: t("Mode"), render: (o) => (o.mode === "auto" ? t("Auto") : t("Manual")) },
                      { key: "gap", label: t("Gap"), render: (o) => (o.has_steward ? t("Held fixes without an owner") : t("No steward assigned")) },
                      { key: "n", label: t("Without an owner"), align: "end", sort: (o) => o.unrouted, render: (o) => whole(o.unrouted) },
                    ]}
                  />
                );
              }}
            </Gate>
          ) : null}
          {tab === "undo" ? (
            <Gate q={team} label={t("Loading the queue")}>
              {(d) => {
                const rows = batches(d.items);
                return rows.length === 0 ? <EmptyState heading={t("No batches")} body={t("No auto batch is open to undo.")} /> : (
                  <DataTable<(typeof rows)[number]>
                    label={t("Auto batches")}
                    rows={rows}
                    rowKey={(b) => b.id}
                    columns={[
                      { key: "name", label: t("Batch"), render: (b) => b.name },
                      { key: "n", label: t("Fixes"), align: "end", sort: (b) => b.n, render: (b) => whole(b.n) },
                      { key: "act", label: "", render: (b) => <Button title={can("approve") ? undefined : roleReason("approve")} variant="secondary" disabled={undoAuto.isPending || !can("approve")} onClick={() => setUndo(b)}>{t("Undo this batch")}</Button> },
                    ]}
                  />
                );
              }}
            </Gate>
          ) : null}
        </TabPanel>
        <Confirm open={undo !== null} title={t("Undo {n} fixes?", { n: undo?.n ?? 0 })} confirmLabel={t("Undo batch")} cancelLabel={t("Cancel")} danger onCancel={() => setUndo(null)} onConfirm={() => undo && undoAuto.mutate(undo.id)}>
          <p>{t("The values the engine wrote in {name} go back to what they were.", { name: undo?.name ?? "" })}</p>
        </Confirm>
      </div>
    </Card>
  );
}
