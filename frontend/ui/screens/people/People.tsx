"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { remindPerson, type Person } from "@/lib/api/v2/people";
import { createShareLink, getAllDelegations, listShareLinks, revokeShareLink } from "@/lib/api/v2/roles";
import { statusBadge } from "@/lib/v2/status-vocab";
import { useNextSteps, usePeople } from "@/lib/v2/approvals-queries";
import { relTime, whole } from "@/lib/v2/format";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { objectsLine, roleWord, slaMet, slaWord, sortPeople } from "@/lib/v2/people";
import { ActionMenu, Badge, Blank, Button, Card, DataTable, EmptyState, ErrorState, Field, FieldChip, Input, KpiStrip, Popover, Select, Skeleton, useAletheiaScope, useSheet, useToast } from "@/ui/kit";
import { SetupHead } from "@/ui/screens/setup/SetupHead";
import { Gate, day, refreshV2, useQ } from "./common";
import { useTeamOptions } from "./TeamAccess";
import { AccessCard } from "./AccessCard";
import { roleReason, useCan } from "@/lib/permissions";

const SECTIONS = [
  { href: "/people/stewardship", label: () => t("Stewardship") },
  { href: "/people/contracts", label: () => t("Contracts") },
  { href: "/people/digests", label: () => t("Digests") },
  { href: "/people/assignments", label: () => t("Assignments") },
  { href: "/people/team", label: () => t("My team") },
];

function ShareCard() {
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const [label, setLabel] = useState("");
  const [days, setDays] = useState("7");
  const links = useQ(["share-links"], () => listShareLinks());
  const make = useMutation({
    mutationFn: () => createShareLink("/people", {}, Number(days), label.trim() || undefined),
    onSuccess: (l) => { setLabel(""); toast(t("Link made: {url}", { url: l.url }), "good"); void refreshV2(qc); },
  });
  const revoke = useMutation({ mutationFn: (id: string) => revokeShareLink(id), onSuccess: () => void refreshV2(qc) });
  const stateWord = (s: string) => (s === "active" ? t("Active") : s === "expired" ? t("Expired") : t("Revoked"));
  return (
    <Card title={t("Share links")} sub={t("A read-only link to this page for someone without an account.")}>
      <Field label={t("Label")}><Input value={label} onChange={(e) => setLabel(e.target.value)} /></Field>
      <Field label={t("Expires after")}>
        <Select value={days} onChange={(e) => setDays(e.target.value)} options={[{ value: "1", label: t("1 day") }, { value: "7", label: t("7 days") }, { value: "30", label: t("30 days") }]} />
      </Field>
      <Button title={can("export") ? undefined : roleReason("export")} variant="primary" disabled={make.isPending || !can("export")} onClick={() => make.mutate()}>{t("Make a link")}</Button>
      <Gate q={links} label={t("Loading links")}>
        {(d) => d.links.length === 0 ? <EmptyState heading={t("No share links")} body={t("Make one above to share this page.")} /> : (
          <ul className="mx-list" aria-label={t("Share links")}>
            {d.links.map((l) => (
              <li key={l.id}>
                <span>{l.label ?? l.route}</span>{" "}
                <span className="mx-muted">{stateWord(l.state_word)}, {t("{n} opens", { n: l.open_count })}, {t("expires {d}", { d: day(l.expires_at) })}</span>{" "}
                {l.state_word === "active" ? <Button variant="ghost" onClick={() => revoke.mutate(l.id)}>{t("Revoke")}</Button> : null}
              </li>
            ))}
          </ul>
        )}
      </Gate>
    </Card>
  );
}

/** Every delegation in the tenant: who covers whom, and when. Only people who manage users may see it (GET /delegations). */
function DelegationsCard() {
  const all = useQ(["delegations", "all"], () => getAllDelegations());
  return (
    <Card title={t("Delegations across the team")} sub={t("Who covers whose approvals, and when.")}>
      <Gate q={all} label={t("Loading delegations")}>
        {(d) => d.delegations.length === 0 ? <EmptyState heading={t("No delegations")} body={t("Nobody has handed their approvals to someone else.")} /> : (
          <DataTable label={t("Delegations across the team")} rows={d.delegations} rowKey={(x) => x.id}
            columns={[
              { key: "from", label: t("Away"), render: (x) => x.from_name },
              { key: "to", label: t("Covered by"), render: (x) => x.to_name },
              { key: "when", label: t("When"), render: (x) => `${day(x.starts_on)} ${t("to")} ${day(x.ends_on)}` },
              { key: "why", label: t("Reason"), render: (x) => x.reason ?? "" },
              { key: "state", label: t("Status"), render: (x) => <Badge {...statusBadge(x.state)} /> },
            ]} />
        )}
      </Gate>
    </Card>
  );
}

export function People() {
  const can = useCan();
  useInterfaceLang();
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const sheet = useSheet();
  const people = usePeople();
  const next = useNextSteps();
  const team = useTeamOptions();
  const remind = useMutation({
    mutationFn: (id: string) => remindPerson(id),
    onSuccess: () => { toast(t("Reminder sent"), "good"); void refreshV2(qc); },
  });
  const list = people.data?.people ?? [];
  const late = list.reduce((n, p) => n + p.overdue, 0);
  const waiting = list.reduce((n, p) => n + p.approvals_waiting, 0);

  useAletheiaScope({
    key: "people",
    label: t("Asking about people"),
    suggestions: [t("Who is behind?"), t("Who has approvals waiting?")],
    answer: (prompt) => {
      const behind = sortPeople(list, "overdue").filter((p) => p.overdue > 0).slice(0, 3);
      if (prompt === t("Who has approvals waiting?")) {
        const w = sortPeople(list, "approvals").filter((p) => p.approvals_waiting > 0).slice(0, 3);
        return { text: w.length ? t("{n} approvals wait, most with {name}.", { n: waiting, name: w[0].name }) : t("No approvals wait."), evidence: w.map((p) => `${p.name}: ${p.approvals_waiting}`) };
      }
      return { text: behind.length ? t("{n} items are overdue, most with {name}.", { n: late, name: behind[0].name }) : t("Nobody is behind."), evidence: behind.map((p) => `${p.name}: ${p.overdue}`) };
    },
  });

  if (people.isPending) return <Skeleton lines={8} label={t("Loading people")} />;
  if (people.isError) return <ErrorState heading={t("People could not be loaded")} retryLabel={t("Try again")} onRetry={() => void people.refetch()} />;

  const rows = sortPeople(list, "open");
  const open = (id: string, arg?: unknown) => sheet.open(id, arg);
  return (
    <>
      <SetupHead at="people" crumb={t("People and licence")}
        headline={t("{n} people with work, {late} items overdue, {w} approvals waiting", { n: list.length, late, w: waiting })}
        lead={t("Who can sign in, what each role may do, and who has work waiting.")}
        actions={<>
          <Button title={can("manage_users") ? undefined : roleReason("manage_users")} disabled={!can("manage_users")} variant="primary" onClick={() => open("invite")}>{t("Invite a person")}</Button>
          <Button title={can("assign") ? undefined : roleReason("assign")} disabled={!can("assign")} variant="secondary" onClick={() => open("balance")}>{t("Balance the work")}</Button>
          <ActionMenu label={t("More")} items={[
            { id: "delegations", label: t("Delegations"), onClick: () => open("delegations") },
            ...(team.data?.scopes.length ? [{ id: "team-roles", label: t("Team roles"), onClick: () => open("team-roles") }] : []),
          ]} />
        </>}
      />
      <nav className="mx-links" aria-label={t("People and governance")}>
        {SECTIONS.map((s) => <Button key={s.href} variant="ghost" href={withFixture(s.href, fx)}>{s.label()}</Button>)}
      </nav>
      <KpiStrip label={t("People summary")} cells={[
        { label: t("People"), value: whole(list.length), note: t("People in this list") },
        { label: t("Overdue"), value: whole(late), note: t("Overdue items across everyone") },
        { label: t("Approvals waiting"), value: whole(waiting), note: t("Approvals waiting across everyone") },
      ]} />
      <Card title={t("Everyone")} sub={t("The first row is you. Select a row for the person.")}>
        {rows.length === 0 ? <EmptyState heading={t("No people yet")} body={t("Invite the first person.")} /> : (
          <DataTable<Person> id="people-1" viewMenu
            label={t("People")}
            rows={rows}
            rowKey={(p) => p.id}
            onSelect={(p) => open("person", p)}
            columns={[
              { key: "name", label: t("Person"), sort: (p) => p.name, render: (p) => <span>{p.name}{p.is_me ? ` (${t("you")})` : ""} <span className="mx-muted">{roleWord(p.role)}</span></span> },
              { key: "objects", label: t("Objects"), render: (p) => (p.objects_owned.length ? (
                <span className="mx-chips">
                  {p.objects_owned.slice(0, 2).map((o) => <FieldChip key={o.module} code={o.module} description={o.label} />)}
                  {p.objects_owned.length > 2 ? (
                    <Popover label={t("All objects of {name}", { name: p.name })} trigger={t("+{n} more", { n: p.objects_owned.length - 2 })} triggerClassName="mx-linkbtn">
                      {() => <ul className="mx-list">{p.objects_owned.slice(2).map((o) => <li key={o.module}><FieldChip code={o.module} description={o.label} /></li>)}</ul>}
                    </Popover>
                  ) : null}
                </span>
              ) : <Blank>{t("Owns no objects")}</Blank>) },
              { key: "roles", label: t("Roles"), sort: (p) => p.objects_owned.length, render: (p) => objectsLine(p) ?? "" },
              { key: "open", label: t("Open"), align: "end", sort: (p) => p.open_work, render: (p) => whole(p.open_work) },
              { key: "appr", label: t("Approvals"), align: "end", sort: (p) => p.approvals_waiting, render: (p) => whole(p.approvals_waiting) },
              { key: "late", label: t("Overdue"), align: "end", sort: (p) => p.overdue, render: (p) => (p.overdue > 0 && !p.is_me ? <button type="button" className="mx-linkbtn" onClick={(e) => { e.stopPropagation(); remind.mutate(p.id); }}>{t("Remind {n}", { n: p.overdue })}</button> : whole(p.overdue)) },
              { key: "sla", label: t("SLA met"), align: "end", sort: (p) => slaMet(p) ?? -1, render: (p) => (slaMet(p) === null ? <Blank>{t("No closed tasks")}</Blank> : `${slaMet(p)}%${p.sla_hours ? `, ${slaWord(p.sla_hours)}` : ""}`) },
              { key: "br", label: t("Breaches"), align: "end", sort: (p) => p.breaches_this_month, render: (p) => whole(p.breaches_this_month) },
              { key: "last", label: t("Last action"), sort: (p) => p.last_action_at ?? "", render: (p) => (p.last_action_at ? relTime(p.last_action_at) : t("Never")) },
            ]}
          />
        )}
      </Card>
      <Card title={t("Your next steps")}>
        <Gate q={next} label={t("Loading next steps")}>
          {(d) => d.items.length === 0 ? <EmptyState heading={t("Nothing waits for you")} body={t("Open the work queue to pick up something new.")} /> : (
            <ul className="mx-list" aria-label={t("Your next steps")}>
              {d.items.map((s) => <li key={`${s.kind}-${s.id}`}><Button variant="ghost" href={withFixture(s.href, fx)}>{s.title || t("Overdue")}</Button> <span className="mx-muted">{s.count}</span></li>)}
            </ul>
          )}
        </Gate>
      </Card>
      <AccessCard />
      {can("manage_users") ? <DelegationsCard /> : null}
      <ShareCard />
    </>
  );
}
