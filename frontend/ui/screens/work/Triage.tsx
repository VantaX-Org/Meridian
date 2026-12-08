"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { bulkTriage, getAssignable, getTriageMetrics, getTriageQueue, type BulkAction, type QueueItem } from "@/lib/api/v2/triage";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { roleReason } from "@/lib/permissions";
import { useWorkGroups } from "@/lib/v2/work-queries";
import { useRuleText } from "@/lib/v2/sys-queries";
import { Button, Card, Chip, Confirm, DataTable, EmptyState, ErrorState, Field, FieldChip, Input, PageHeader, Select, Skeleton, StatTile, useAletheiaScope } from "@/ui/kit";
import { ObjChip } from "./ObjChip";
import { day, personLabel, sevLabel, useDo } from "./shared";
import { useCrumbs } from "@/ui/screens/flow";
import { useCan } from "@/lib/permissions";

const ACTIONS: { value: BulkAction; label: () => string }[] = [
  { value: "acknowledge", label: () => t("Acknowledge") },
  { value: "assign", label: () => t("Assign") },
  { value: "release", label: () => t("Release to the pool") },
  { value: "snooze", label: () => t("Snooze") },
  { value: "unsnooze", label: () => t("Wake up") },
  { value: "priority", label: () => t("Set priority") },
];

/** Everything waiting for a person, by how late it is, with bulk actions. */
export function Triage({ inSheet = false }: { inSheet?: boolean } = {}) {
  useInterfaceLang();
  const fx = useFixture();
  const run = useDo();
  const may = useCan()("assign");
  const [who, setWho] = useState("me");
  const [snoozed, setSnoozed] = useState(false);
  const [bucket, setBucket] = useState<"overdue" | "due_today" | "later">("overdue");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [action, setAction] = useState<BulkAction>("acknowledge");
  const [user, setUser] = useState("");
  const [reason, setReason] = useState("");
  const [until, setUntil] = useState("");
  const [now, setNow] = useState(() => Date.now());
  const [prio, setPrio] = useState("1");
  const [ask, setAsk] = useState(false);
  // rows the last Apply moved out of this view, hidden at once so the list never shows them stale
  const [gone, setGone] = useState<Set<string>>(new Set());
  const [said, setSaid] = useState("");
  const q = useQuery({ queryKey: ["v2", "triage", fx, who, snoozed], queryFn: () => getTriageQueue(who, snoozed), retry: false });
  const people = useQuery({ queryKey: ["v2", "triage-people", fx], queryFn: getAssignable, retry: false });
  const met = useQuery({ queryKey: ["v2", "triage-metrics", fx], queryFn: () => getTriageMetrics(8), retry: false });
  const items = (q.data?.[bucket].items ?? []).filter((i) => !gone.has(i.id));
  const folk = people.data ?? [];
  const nameOf = (id: string): string => { const p = folk.find((x) => x.id === id); return p ? personLabel(p, folk) : id; };
  const groups = useWorkGroups({});
  const libText = useRuleText();
  const ruleText = new Map((groups.data?.groups ?? []).map((g) => [g.check_id, g.message ?? undefined]));
  const m = met.data;

  useAletheiaScope({
    key: "triage", label: t("Asking about the triage queue"), suggestions: [t("What is late?")],
    answer: () => ({
      text: t("{n} items are overdue.", { n: q.data?.overdue.count ?? 0 }),
      evidence: (q.data?.overdue.items ?? []).slice(0, 3).map((i) => `${i.check_id ?? i.id}`), actions: [],
    }),
  });

  const flip = (id: string) => setPicked((p) => { const n = new Set(p); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const chosen = items.filter((i) => picked.has(i.id));
  const allPicked = items.length > 0 && chosen.length === items.length;
  const flipAll = () => setPicked(allPicked ? new Set() : new Set(items.map((i) => i.id)));
  const need = (action === "assign" && !user) || (action === "snooze" && (!reason.trim() || !until || !(new Date(until).getTime() > now))) || (action === "priority" && !(Number(prio) >= 1 && Number(prio) <= 5));
  const why = !may ? t("Your role cannot triage items.")
    : !chosen.length ? t("Pick at least one item.")
    : action === "assign" && !user ? t("Pick a person.")
    : action === "snooze" && !reason.trim() ? t("Say why to snooze.")
    : action === "snooze" && (!until || !(new Date(until).getTime() > now)) ? t("Pick a time in the future.")
    : action === "priority" && need ? t("Pick a priority from 1 to 5.") : "";
  // an action takes a row out of this view when it assigns it away, releases it from a named queue, or snoozes it while snoozed rows are hidden
  const leaves = (a: BulkAction): boolean => (a === "assign" ? who !== "all" && who !== user : a === "release" ? who !== "all" && who !== "unassigned" : a === "snooze" ? !snoozed : false);
  const doneText = (n: number): string => (action === "assign" ? t("{n} items assigned to {name}.", { n, name: nameOf(user) }) : t("{n} items updated.", { n }));
  const apply = async () => {
    setAsk(false);
    let n = 0;
    const done = new Set<string>();
    for (const kind of ["issue", "queue"] as const) {
      const ids = chosen.filter((i) => i.kind === kind).map((i) => i.id);
      if (!ids.length) continue;
      const r = await run(() => bulkTriage({ kind, ids, action, user_id: action === "assign" ? user : undefined, reason: action === "snooze" ? reason : undefined, until: action === "snooze" ? new Date(until).toISOString() : undefined, priority: action === "priority" ? Number(prio) : undefined }), (r) => doneText(r.updated));
      if (!r) break;
      n += r.updated;
      for (const id of ids) done.add(id);
    }
    if (done.size && leaves(action)) setGone((g) => new Set([...g, ...done]));
    // a failed kind keeps its rows picked so the person can try again; the rest are done
    setPicked((p) => new Set([...p].filter((id) => !done.has(id))));
    setSaid(n ? doneText(n) : "");
  };
  const refilter = () => { setPicked(new Set()); setGone(new Set()); setSaid(""); };

  const crumbs = useCrumbs();
  return (
    <>
      {/* In the fix screen's side sheet the sheet names the tool; a second page header would make a page inside a page. */}
      {inSheet ? <p className="mx-muted">{t("Who must act next, latest first")}</p> : <PageHeader crumbs={crumbs("work", t("Triage"))} title={t("Triage")} context={t("Who must act next, latest first")} />}
      {m ? (
        <dl className="mx-tiles">
          <StatTile label={t("Unassigned")} value={m.unassigned} note={t("Items with no owner")} />
          <StatTile label={t("Breached")} value={m.breach_count} note={t("Items past their SLA")} />
          <StatTile label={t("Within SLA")} value={m.sla_attainment_pct == null ? "-" : `${Math.round(m.sla_attainment_pct)}%`} note={t("Share closed inside the SLA")} />
          <StatTile label={t("Hours to resolve")} value={m.mttr_hours == null ? "-" : Math.round(m.mttr_hours)} note={t("Average time to close an item")} />
        </dl>
      ) : null}
      <div className="mx-links">
        <Select aria-label={t("Whose queue")} value={who} onChange={(e) => { setWho(e.target.value); refilter(); }}
          options={[{ value: "me", label: t("Mine") }, { value: "unassigned", label: t("Unassigned") }, { value: "all", label: t("Everyone") }, ...folk.map((p) => ({ value: p.id, label: personLabel(p, folk) }))]} />
        <Chip selected={snoozed} onClick={() => { setSnoozed(!snoozed); refilter(); }}>{t("Show snoozed")}</Chip>
      </div>
      <div className="mx-chips" role="group" aria-label={t("Buckets")}>
        {(["overdue", "due_today", "later"] as const).map((b) => (
          <Chip key={b} selected={bucket === b} count={q.data?.[b].count} onClick={() => { setBucket(b); setPicked(new Set()); }}>
            {b === "overdue" ? t("Overdue") : b === "due_today" ? t("Due today") : t("Later")}
          </Chip>
        ))}
      </div>
      <Card title={t("Queue")} sub={t("{n} selected", { n: chosen.length })}>
        {q.isLoading ? <Skeleton lines={5} label={t("Loading the queue")} /> : q.isError ? <ErrorState heading={t("The queue could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /> : !items.length ? <EmptyState heading={t("Nothing is waiting here")} body={t("Pick another filter, or open the work queue.")} action={<Button href="/work">{t("Open the work queue")}</Button>} /> : (
          <>
          <label className="mx-muted"><input type="checkbox" checked={allPicked} onChange={flipAll} /> {t("Select all {n} shown", { n: items.length })}</label>
          <DataTable label={t("Queue")} rows={items} rowKey={(i: QueueItem) => i.id}
            columns={[
              { key: "p", label: t("Pick"), render: (i) => <input type="checkbox" aria-label={t("Pick {id}", { id: i.id })} checked={picked.has(i.id)} onChange={() => flip(i.id)} /> },
              { key: "o", label: t("Object"), render: (i) => (i.module ? <ObjChip code={i.module} /> : "") },
              { key: "r", label: t("Rule"), render: (i) => (i.check_id ? <FieldChip code={i.check_id} description={ruleText.get(i.check_id) ?? libText(i.check_id)} /> : "") },
              { key: "s", label: t("Severity"), render: (i) => (i.severity ? sevLabel(i.severity) : ""), sort: (i) => i.severity ?? "" },
              { key: "d", label: t("Due"), render: (i) => day(i.due_at ?? ""), sort: (i) => i.due_at ?? "" },
              { key: "k", label: t("Rank"), render: (i) => Math.round(i.rank_score), sort: (i) => i.rank_score, align: "end" },
            ]} />
          </>
        )}
      </Card>
      <Card title={t("Bulk action")} sub={t("Applies to the picked items.")}>
        <Field label={t("Action")}><Select value={action} onChange={(e) => setAction(e.target.value as BulkAction)} options={ACTIONS.map((a) => ({ value: a.value, label: a.label() }))} /></Field>
        {action === "assign" ? <Field label={t("Assign to")}><Select value={user} onChange={(e) => setUser(e.target.value)} options={[{ value: "", label: t("Pick a person") }, ...folk.map((p) => ({ value: p.id, label: personLabel(p, folk) }))]} /></Field> : null}
        {action === "snooze" ? (
          <>
            <Field label={t("Why snooze")}><Input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
            <Field label={t("Until")}><Input type="datetime-local" value={until} onChange={(e) => { setNow(Date.now()); setUntil(e.target.value); }} /></Field>
          </>
        ) : null}
        {action === "priority" ? <Field label={t("Priority (1 is highest)")}><Input type="number" min={1} max={5} value={prio} onChange={(e) => setPrio(e.target.value)} /></Field> : null}
        <Button variant="primary" disabled={!chosen.length || need || !may} title={!may ? roleReason("assign") : !chosen.length ? t("Tick at least one item first.") : need ? t("Fill in the missing choice first.") : undefined} onClick={() => setAsk(true)}>{t("Apply to {n} items", { n: chosen.length })}</Button>
        {why ? <span role="status" className="mx-muted"> {why}</span> : null}
        {said ? <p role="status" aria-live="polite">{said}</p> : null}
      </Card>
      <Confirm open={ask} title={t("Apply this action?")} confirmLabel={t("Apply")} cancelLabel={t("Cancel")} onConfirm={() => void apply()} onCancel={() => setAsk(false)}>
        {t("{n} items change.", { n: chosen.length })}
      </Confirm>
    </>
  );
}
