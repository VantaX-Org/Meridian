"use client";

/**
 * Stewardship hub (route /approvals?view=stewardship): the inbox of fixes waiting on a person, the team and who is late, handoffs and
 * delegation, held fixes that need a decision, escalations and the numbers. The metrics view stays at /people/stewardship.
 */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { assignStewardItem, bulkApproveSteward, escalateStewardItem, getStewardMetrics, listStewardQueue, resolveStewardItem, type StewardItem } from "@/lib/api/v2/stewardship";
import { getStewardQueue, getStewardTeam, type QueueItem } from "@/lib/api/v2/steward-queue";
import { createDelegation, getAllDelegations, revokeDelegation, addComment, getComments, type Delegation } from "@/lib/api/v2/roles";
import { getOwners, sendOwnerDigests, type DataOwner } from "@/lib/api/owners";
import { useCurrentUser } from "@/context/auth-context";
import { roleReason, useCan } from "@/lib/permissions";
import { isDenied } from "@/lib/v2/denied";
import { relTime, whole } from "@/lib/v2/format";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { labelText, moduleText } from "@/lib/v2/labels";
import {
  AletheiaInline, BarList, Button, Card, DataTable, DeniedState, EmptyState, Field, FieldChip, Input, KpiStrip, PageHeader, Select, Stepper,
  TabPanel, Tabs, Toggle, useAletheia, useToast,
} from "@/ui/kit";
import { useCrumbs } from "@/ui/screens/flow";
import { Gate, day, refreshV2, useQ } from "./common";

type Tab = "inbox" | "team" | "handoffs" | "conflicts" | "escalations" | "metrics";
const held = (r: string | null | undefined): string => {
  switch (r) {
    case "manual_mode": return t("The object is in Manual mode");
    case "not_rule_proposal": return t("The fix did not come from a rule");
    case "low_confidence": return t("Confidence is below the auto threshold");
    case "no_value": return t("The rule gave no value");
    case "not_applied": return t("The engine could not write it");
    default: return "";
  }
};
const conf = (v: number | null) => (v === null ? "" : `${Math.round(v * 100)}%`);

export function StewardshipHub() {
  useInterfaceLang();
  const fx = useFixture();
  const crumbs = useCrumbs();
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const chat = useAletheia();
  const me = useCurrentUser();
  const [tab, setTab] = useState<Tab>("inbox");
  const [picked, setPicked] = useState<string[]>([]);
  const [to, setTo] = useState("");
  const [digest, setDigest] = useState(true);
  const [away, setAway] = useState({ to: "", from: "", until: "", reason: "" });
  const [thread, setThread] = useState<string | null>(null);
  const [reply, setReply] = useState("");

  const metrics = useQ(["hub-metrics"], getStewardMetrics);
  const inbox = useQ(["hub-inbox"], () => listStewardQueue({ status: "open" }));
  const team = useQ(["hub-team"], getStewardTeam);
  const owners = useQ(["hub-owners"], () => getOwners("object"), tab === "team");
  const delegations = useQ(["hub-delegations"], getAllDelegations, tab === "handoffs");
  const heldQ = useQ(["hub-held"], () => getStewardQueue("team"), tab === "handoffs" || tab === "conflicts");
  const esc = useQ(["hub-escalated"], () => listStewardQueue({ status: "escalated" }), tab === "escalations");
  const comments = useQ(["hub-thread", thread ?? ""], () => getComments("batch", thread as string), thread !== null);

  const done = (msg: string) => { toast(msg, "good"); setPicked([]); void refreshV2(qc); };
  const fail = () => toast(t("The change was not saved."), "bad");
  const approve = useMutation({
    mutationFn: async (ids: string[]) => { for (const id of ids) await resolveStewardItem(id, "approve"); return ids.length; },
    onSuccess: (n) => done(t("{n} items approved", { n })), onError: fail,
  });
  const approveSure = useMutation({ mutationFn: (ids: string[]) => bulkApproveSteward(ids), onSuccess: (r) => done(t("{n} items approved", { n: r.approved })), onError: fail });
  const reassign = useMutation({
    mutationFn: async (ids: string[]) => { for (const id of ids) await assignStewardItem(id, to || null); return ids.length; },
    onSuccess: (n) => done(t("{n} items assigned", { n })), onError: fail,
  });
  const escalate = useMutation({
    mutationFn: async (ids: string[]) => { for (const id of ids) await escalateStewardItem(id); return ids.length; },
    onSuccess: (n) => done(t("{n} items escalated", { n })), onError: fail,
  });
  const digests = useMutation({ mutationFn: () => sendOwnerDigests({}), onSuccess: (r) => done(t("{n} digests sent", { n: r.sent })), onError: fail });
  const delegate = useMutation({
    mutationFn: () => createDelegation({ to_user_id: away.to, starts_on: away.from, ends_on: away.until, reason: away.reason || undefined }),
    onSuccess: () => { setAway({ to: "", from: "", until: "", reason: "" }); done(t("Delegation saved.")); }, onError: fail,
  });
  const revoke = useMutation({ mutationFn: (id: string) => revokeDelegation(id), onSuccess: () => done(t("Delegation ended.")), onError: fail });
  const say = useMutation({
    mutationFn: () => addComment("batch", thread as string, reply, []),
    onSuccess: () => { setReply(""); void refreshV2(qc); }, onError: fail,
  });
  const takeOver = useMutation({ mutationFn: (id: string) => assignStewardItem(id, me?.id ?? null), onSuccess: () => done(t("You took it over.")), onError: fail });

  if (isDenied(metrics.error) || isDenied(inbox.error)) return <DeniedState />;

  const m = metrics.data;
  const members = team.data?.members ?? [];
  const people = (m?.steward_breakdown ?? []).slice(0, 4);
  const who = members.map((u) => ({ value: u.id, label: u.name ?? u.email ?? u.id }));
  const chosen = picked.length;
  const guard = can("approve") ? undefined : roleReason("approve");

  return (
    <div className="mx-col">
      <PageHeader crumbs={crumbs("people", t("Stewardship"))} title={t("Stewardship")}
        context={m ? t("{n} waiting, {late} late", { n: whole(m.backlog_total), late: whole(m.overdue_count) }) : undefined}
        actions={<>
          <Button variant="primary" disabled={!can("approve") || chosen === 0 || approve.isPending} title={guard ?? t("Approve the rows you ticked in the inbox")} onClick={() => approve.mutate(picked)}>{t("Approve {n} selected", { n: chosen })}</Button>
          <Button title={t("Open owners and stewards for each object")} onClick={() => setTab("team")}>{t("Rules for routing")}</Button>
          <Button title={t("Hand your queue to someone while you are away")} onClick={() => setTab("handoffs")}>{t("Delegate while away")}</Button>
        </>} />

      <div className="mx-tiles" aria-label={t("Stewards and their late items")}>
        {people.length === 0 ? <EmptyState heading={t("No stewards yet")} body={t("Assign a steward to an object to see their load here.")} /> : people.map((p) => (
          <Card key={p.user_id} title={p.name ?? p.user_id} sub={t("{n} late", { n: whole(p.overdue) })}>
            <span className="mx-muted">{t("{open} open, {done} resolved", { open: whole(p.open), done: whole(p.resolved) })}</span>
          </Card>
        ))}
      </div>

      <AletheiaInline variant="strip" title={t("Aletheia")} scope={t("Scoped to stewardship")} question={null}
        answer={m ? [t("{late} of {n} waiting items are past their due date.", { late: whole(m.overdue_count), n: whole(m.backlog_total) })] : []}
        empty={t("The stewardship numbers are still loading.")} evidenceLabel={t("Evidence")}
        evidence={m ? [{ id: "E1", label: t("E1 {n} items by status", { n: whole(Object.values(m.items_by_status).reduce((a, b) => a + b, 0)) }) }] : []}
        actions={[
          { id: "rebalance", label: t("Rebalance"), title: t("Open the team view to move work to people with room"), onClick: () => setTab("team") },
          { id: "digests", label: t("Send digests"), title: t("Write the weekly digest for every owner now"), onClick: () => digests.mutate() },
        ]}
        askLabel={t("Ask Aletheia")} askPlaceholder={t("Ask about the queue")} askButton={t("Ask")} onAsk={(q) => void chat.ask(q)} />

      <Tabs idBase="hub" label={t("Stewardship views")} value={tab} onChange={(v) => setTab(v as Tab)} items={[
        { id: "inbox", label: t("My inbox"), badge: inbox.data ? String(inbox.data.total) : undefined },
        { id: "team", label: t("Team") }, { id: "handoffs", label: t("Handoffs") },
        { id: "conflicts", label: t("Conflicts and stale fixes") }, { id: "escalations", label: t("Escalations") }, { id: "metrics", label: t("Metrics") },
      ]} />
      <TabPanel idBase="hub" value={tab}>
        {tab === "inbox" ? (
          <Gate q={inbox} label={t("Loading the inbox")}>
            {(d) => d.items.length === 0 ? <EmptyState heading={t("Inbox clear")} body={t("Nothing waits for you. New items arrive after the next run.")} /> : (
              <DataTable<StewardItem> label={t("Items waiting for a decision")} rows={d.items} rowKey={(r) => r.id} selection="multi" selectedKeys={picked} onSelectedKeys={setPicked} height={420}
                toolbar={<span className="mx-chips">
                  <Select aria-label={t("Give them to")} value={to} onChange={(e) => setTo(e.target.value)} options={[{ value: "", label: t("Choose a person") }, ...who]} />
                  <Button disabled={!can("approve") || !to || chosen === 0} title={guard ?? t("Give the ticked rows to the chosen person")} onClick={() => reassign.mutate(picked)}>{t("Reassign")}</Button>
                  <Button disabled={!can("approve") || chosen === 0} title={guard ?? t("Send the ticked rows up to the next level")} onClick={() => escalate.mutate(picked)}>{t("Escalate")}</Button>
                  <Button disabled={!can("approve") || chosen === 0} title={guard ?? t("Approve the ticked rows the engine is sure about")} onClick={() => approveSure.mutate(picked)}>{t("Approve the confident ones")}</Button>
                </span>}
                columns={[
                  { key: "t", label: t("Item"), render: (r) => <span><FieldChip code={r.item_type} description={labelText(r.item_type)} /> {r.source_title ?? r.source_id}</span> },
                  { key: "o", label: t("Object"), render: (r) => (r.source_module ? <FieldChip code={r.source_module} description={moduleText(r.source_module)} /> : r.domain) },
                  { key: "a", label: t("Aletheia says"), render: (r) => (r.ai_recommendation ? `${r.ai_recommendation} ${conf(r.ai_confidence)}` : t("No suggestion")) },
                  { key: "d", label: t("Due"), render: (r) => day(r.due_at) },
                  { key: "s", label: t("SLA"), render: (r) => (r.sla_state ? labelText(r.sla_state) : "") },
                ]} />
            )}
          </Gate>
        ) : null}
        {tab === "team" ? (
          <div className="mx-col">
            <Gate q={team} label={t("Loading the team")}>
              {(d) => d.members.length === 0 ? <EmptyState heading={t("No team yet")} body={t("Invite stewards to share the work.")} /> : (
                <BarList label={t("Open fixes per person")} items={d.members.map((u) => ({ id: u.id, label: u.name ?? u.email ?? u.id, value: u.open_fixes, display: whole(u.open_fixes) }))} />
              )}
            </Gate>
            <Gate q={owners} label={t("Loading owners")}>
              {(d) => d.length === 0 ? <EmptyState heading={t("No owners set")} body={t("Name an owner and steward for each object so fixes route to them.")} /> : (
                <DataTable<DataOwner> label={t("Owners and stewards by object")} rows={d} rowKey={(o) => `${o.kind}|${o.ref}`}
                  columns={[
                    { key: "o", label: t("Object"), render: (o) => <FieldChip code={o.ref} description={moduleText(o.ref)} /> },
                    { key: "w", label: t("Owner"), render: (o) => o.owner_name ?? t("Nobody") },
                    { key: "s", label: t("Steward"), render: (o) => o.steward_name ?? t("Nobody") },
                    { key: "u", label: t("Changed"), render: (o) => (o.updated_at ? relTime(o.updated_at) : "") },
                  ]} />
              )}
            </Gate>
            <div className="mx-links">
              <Toggle label={t("Daily digest")} checked={digest} onChange={setDigest} />
              <Button disabled={digests.isPending} title={t("Write the weekly digest for every owner now")} onClick={() => digests.mutate()}>{t("Send digests now")}</Button>
            </div>
          </div>
        ) : null}
        {tab === "handoffs" ? (
          <div className="mx-col">
            <Card title={t("Delegate while away")} sub={t("They see your queue between these dates")}>
              <div className="mx-row">
                <Field label={t("Hand over to")}><Select value={away.to} onChange={(e) => setAway({ ...away, to: e.target.value })} options={[{ value: "", label: t("Choose a person") }, ...who]} /></Field>
                <Field label={t("From")}><Input type="date" value={away.from} onChange={(e) => setAway({ ...away, from: e.target.value })} /></Field>
                <Field label={t("Until")}><Input type="date" value={away.until} onChange={(e) => setAway({ ...away, until: e.target.value })} /></Field>
                <Field label={t("Reason")}><Input value={away.reason} onChange={(e) => setAway({ ...away, reason: e.target.value })} /></Field>
                <Button disabled={!away.to || !away.from || !away.until || delegate.isPending} title={t("Save the delegation")} onClick={() => delegate.mutate()}>{t("Delegate")}</Button>
              </div>
            </Card>
            <Gate q={delegations} label={t("Loading delegations")}>
              {(d) => d.delegations.length === 0 ? <EmptyState heading={t("No delegations")} body={t("Nobody is covering for anybody right now.")} /> : (
                <DataTable<Delegation> label={t("Delegations")} rows={d.delegations} rowKey={(x) => x.id}
                  columns={[
                    { key: "f", label: t("From"), render: (x) => x.from_name },
                    { key: "t", label: t("To"), render: (x) => x.to_name },
                    { key: "w", label: t("Dates"), render: (x) => `${day(x.starts_on)} ${t("to")} ${day(x.ends_on)}` },
                    { key: "s", label: t("State"), render: (x) => labelText(x.state) },
                    { key: "a", label: "", render: (x) => (x.state === "active" || x.state === "scheduled" ? <Button variant="ghost" title={t("End this delegation now")} onClick={() => revoke.mutate(x.id)}>{t("End")}</Button> : "") },
                  ]} />
              )}
            </Gate>
            <Gate q={heldQ} label={t("Loading handoff threads")}>
              {(d) => {
                const batches = [...new Map(d.items.filter((i) => i.batch_id).map((i) => [i.batch_id as string, i])).values()];
                return batches.length === 0 ? <EmptyState heading={t("No threads")} body={t("A thread opens when a batch is handed to a person.")} /> : (
                  <DataTable<QueueItem> label={t("Handoff threads by batch")} rows={batches} rowKey={(i) => i.batch_id as string} onSelect={(i) => setThread(i.batch_id)}
                    columns={[
                      { key: "b", label: t("Batch"), render: (i) => i.batch_name ?? i.batch_id },
                      { key: "o", label: t("Object"), render: (i) => <FieldChip code={i.module} description={moduleText(i.module)} /> },
                      { key: "w", label: t("With"), render: (i) => i.assignee_email ?? t("Nobody") },
                      { key: "a", label: "", render: (i) => (
                        <span className="mx-chips">
                          <Button variant="ghost" title={t("Open the thread")} onClick={() => setThread(i.batch_id)}>{t("Reply")}</Button>
                          <Button variant="ghost" disabled={!can("approve") || !me} title={guard ?? t("Take this item over")} onClick={() => takeOver.mutate(i.id)}>{t("Take over")}</Button>
                          <Button variant="ghost" disabled={!can("approve") || !to} title={guard ?? t("Pass this item to the person chosen in the inbox")} onClick={() => assignStewardItem(i.id, to).then(() => done(t("Passed on."))).catch(fail)}>{t("Pass on")}</Button>
                        </span>
                      ) },
                    ]} />
                );
              }}
            </Gate>
            {thread ? (
              <Card title={t("Thread")} action={<Button variant="ghost" title={t("Close the thread")} onClick={() => setThread(null)}>{t("Close")}</Button>}>
                <Gate q={comments} label={t("Loading the thread")}>
                  {(c) => (
                    <div className="mx-col">
                      {c.comments.length === 0 ? <span className="mx-muted">{t("No messages yet.")}</span> : c.comments.map((x) => <p key={x.id}><b>{x.author_label}</b> {x.body} <span className="mx-muted">{relTime(x.created_at)}</span></p>)}
                      <div className="mx-row">
                        <Input aria-label={t("Write a reply")} value={reply} onChange={(e) => setReply(e.target.value)} />
                        <Button disabled={!reply.trim() || say.isPending} title={t("Send the reply")} onClick={() => say.mutate()}>{t("Reply")}</Button>
                      </div>
                    </div>
                  )}
                </Gate>
              </Card>
            ) : null}
          </div>
        ) : null}
        {tab === "conflicts" ? (
          <Gate q={heldQ} label={t("Loading held fixes")}>
            {(d) => d.items.length === 0 ? <EmptyState heading={t("No conflicts")} body={t("Every fix was applied or is waiting in an inbox.")} /> : (
              <DataTable<QueueItem> label={t("Held and stale fixes")} rows={d.items} rowKey={(i) => i.id} height={420}
                columns={[
                  { key: "o", label: t("Object"), render: (i) => <FieldChip code={i.module} description={moduleText(i.module)} /> },
                  { key: "r", label: t("Record"), render: (i) => `${i.record_key}${i.field ? ` ${i.field}` : ""}` },
                  { key: "c", label: t("In SAP"), render: (i) => i.current_value ?? t("Blank") },
                  { key: "p", label: t("Proposed"), render: (i) => i.proposed_value ?? t("None") },
                  { key: "h", label: t("Why held"), render: (i) => held(i.held_reason) },
                  { key: "a", label: "", render: (i) => (
                    <span className="mx-chips">
                      <Button variant="ghost" disabled={!can("approve")} title={guard ?? t("Accept the proposed value")} onClick={() => resolveStewardItem(i.id, "approve").then(() => done(t("Item approved"))).catch(fail)}>{t("Keep mine")}</Button>
                      <Button variant="ghost" disabled={!can("approve")} title={guard ?? t("Reject the proposal and keep the value in SAP")} onClick={() => resolveStewardItem(i.id, "reject").then(() => done(t("Item rejected"))).catch(fail)}>{t("Keep SAP")}</Button>
                    </span>
                  ) },
                ]} />
            )}
          </Gate>
        ) : null}
        {tab === "escalations" ? (
          <div className="mx-col">
            {m ? <Stepper label={t("Escalation chain")} current={m.items_by_status.escalated ? 2 : 1} steps={[
              { id: "open", label: t("Steward"), hint: whole(m.items_by_status.open ?? 0) },
              { id: "in_progress", label: t("In progress"), hint: whole(m.items_by_status.in_progress ?? 0) },
              { id: "escalated", label: t("Escalated"), hint: whole(m.items_by_status.escalated ?? 0) },
              { id: "resolved", label: t("Resolved"), hint: whole(m.items_by_status.resolved ?? 0) },
            ]} /> : null}
            <Gate q={esc} label={t("Loading escalations")}>
              {(d) => d.items.length === 0 ? <EmptyState heading={t("Nothing escalated")} body={t("Items that pass their due date move up the chain and appear here.")} /> : (
                <DataTable<StewardItem> label={t("Escalated items")} rows={d.items} rowKey={(r) => r.id}
                  columns={[
                    { key: "t", label: t("Item"), render: (r) => r.source_title ?? r.source_id },
                    { key: "d", label: t("Due"), render: (r) => day(r.due_at) },
                    { key: "u", label: t("Updated"), render: (r) => relTime(r.updated_at) },
                    { key: "a", label: "", render: (r) => <Button variant="ghost" disabled={!can("approve")} title={guard ?? t("Approve this escalated item")} onClick={() => resolveStewardItem(r.id, "approve").then(() => done(t("Item approved"))).catch(fail)}>{t("Decide")}</Button> },
                  ]} />
              )}
            </Gate>
          </div>
        ) : null}
        {tab === "metrics" ? (
          <Gate q={metrics} label={t("Loading the numbers")}>
            {(d) => (
              <div className="mx-col">
                <KpiStrip label={t("Stewardship summary")} cells={[
                  { label: t("Backlog"), value: whole(d.backlog_total), note: t("Open stewardship tasks") },
                  { label: t("Overdue"), value: whole(d.overdue_count), note: t("Past their SLA due date") },
                  { label: t("SLA compliance"), value: `${Math.round((d.sla_compliance_rate <= 1 ? d.sla_compliance_rate * 100 : d.sla_compliance_rate))}%`, note: t("Tasks closed within their SLA") },
                ]} />
                <BarList label={t("Closed in time by person")} items={(d.steward_breakdown ?? []).map((p) => ({ id: p.user_id, label: p.name ?? p.user_id, value: p.resolved, display: `${whole(p.resolved)}, ${whole(p.overdue)} ${t("late")}` }))} />
                <Button href={withFixture("/people/stewardship", fx)} title={t("Open the full metrics view")}>{t("Open full metrics")}</Button>
              </div>
            )}
          </Gate>
        ) : null}
      </TabPanel>
    </div>
  );
}
