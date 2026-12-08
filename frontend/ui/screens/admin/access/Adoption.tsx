"use client";

import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Badge, Button, Card, Code, DataTable, EmptyState, Field, Select, Sheet, StatTile, type Column } from "@/ui/kit";
import { statusOf } from "@/lib/v2/status-vocab";
import { useUserAdoption } from "@/lib/v2/admin-queries";
import type { AdoptionStatus, AdoptionUser } from "@/lib/api/v2/admin";
import { loadHelp } from "@/lib/v2/help";
import { relTime } from "@/lib/v2/format";
import { formatDate } from "@/lib/format";
import { roleText } from "@/lib/v2/labels";
import { downloadCsv, tableCsv } from "@/lib/v2/grid-export";
import { t } from "@/lib/v2/i18n";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { Facts, Frame, useSectionChat } from "../common";

const STATUSES: AdoptionStatus[] = ["never", "pending", "done"];
/** Each adoption status borrows the tone of a shared status word. */
const TONE: Record<AdoptionStatus, string> = { never: "not_started", pending: "pending", done: "done" };

export function statusText(s: AdoptionStatus): string {
  return s === "never" ? t("Never signed in") : s === "pending" ? t("Signed in, lessons pending") : t("All lessons done");
}

const when = (iso: string | null): string => (iso ? relTime(iso) : t("Never"));
const exact = (iso: string | null): string | undefined => (iso ? formatDate(iso, "datetime") : undefined);

/** Who signs in, and who has done the help lessons (the training videos). */
export function Adoption() {
  const q = useUserAdoption();
  const help = useQuery({ queryKey: ["help-index"], queryFn: loadHelp, retry: false });
  const [status, setStatus] = useState<AdoptionStatus | "">("");
  const [open, setOpen] = useState<AdoptionUser | null>(null);

  const titles = useMemo(() => new Map((help.data?.chapters ?? []).filter((c) => c.video).map((c) => [c.video as string, c.title])), [help.data]);
  const title = (id: string) => titles.get(id) ?? id;
  const all = q.data?.users ?? [];
  const rows = status ? all.filter((u) => u.status === status) : all;
  const count = (s: AdoptionStatus) => all.filter((u) => u.status === s).length;
  const days = q.data?.window_days ?? 30;

  useSectionChat("adoption", t("Adoption"), [
    t("{n} people: {never} never signed in, {pending} with lessons pending, {done} with all lessons done.", { n: all.length, never: count("never"), pending: count("pending"), done: count("done") }),
  ], [t("Who has not signed in yet?"), t("Who still has lessons to do?")]);

  const cols: Column<AdoptionUser>[] = [
    { key: "name", label: t("User"), sort: (u) => u.name ?? u.email, render: (u) => <Button variant="ghost" type="button" title={t("Show the lessons {name} has not done", { name: u.name ?? u.email })} onClick={() => setOpen(u)}>{u.name ?? u.email}</Button> },
    { key: "role", label: t("Role"), sort: (u) => u.role, render: (u) => <Code code={u.role} description={roleText(u.role)} /> },
    { key: "last", label: t("Last sign-in"), sort: (u) => u.last_login ?? "", render: (u) => <span title={exact(u.last_login)}>{when(u.last_login)}</span> },
    { key: "signins", label: t("Sign-ins, last {n} days", { n: days }), sort: (u) => u.signins_30d, render: (u) => u.signins_30d },
    { key: "lessons", label: t("Lessons"), sort: (u) => u.lessons_done / Math.max(1, u.lessons_total), render: (u) => (
      <span className="mx-links">
        <progress value={u.lessons_done} max={Math.max(1, u.lessons_total)} aria-label={t("{done} of {total} lessons done", { done: u.lessons_done, total: u.lessons_total })} />
        <span>{`${u.lessons_done}/${u.lessons_total}`}</span>
      </span>
    ) },
    { key: "status", label: t("Status"), sort: (u) => STATUSES.indexOf(u.status), render: (u) => <Badge tone={statusOf(TONE[u.status]).tone}>{statusText(u.status)}</Badge> },
  ];

  const exportCsv = () => downloadCsv("user-adoption", tableCsv(
    [
      { key: "name", header: t("User") }, { key: "email", header: t("Email") }, { key: "role", header: t("Role") }, { key: "role_text", header: t("Role description") },
      { key: "last", header: t("Last sign-in") }, { key: "signins", header: t("Sign-ins, last {n} days", { n: days }) },
      { key: "done", header: t("Lessons done") }, { key: "total", header: t("Lessons") }, { key: "status", header: t("Status") }, { key: "not_done", header: t("Lessons not done") },
    ],
    rows.map((u) => ({
      name: u.name ?? "", email: u.email, role: u.role, role_text: roleText(u.role), last: u.last_login ?? "", signins: u.signins_30d,
      done: u.lessons_done, total: u.lessons_total, status: statusText(u.status), not_done: u.lessons_not_done.map(title).join("; "),
    })),
  ));

  const fx = useFixture();
  return (
    <Frame
      slug="adoption"
      title={t("Adoption")}
      lead={t("Who signs in, and who has done the help lessons.")}
      loading={q.isLoading}
      error={q.isError}
      actions={<><Button variant="secondary" href={withFixture("/admin/academy", fx)} title={t("Go to Academy, course completion and certificates")}>{t("Course completion")}</Button><Button variant="secondary" type="button" title={t("Download the rows shown as a CSV file")} onClick={exportCsv} disabled={rows.length === 0}>{t("Export CSV")}</Button></>}
    >
      <dl className="mx-tiles">
        {STATUSES.map((s) => (
          <StatTile key={s} label={statusText(s)} value={count(s)} selected={status === s} title={t("Show only: {status}", { status: statusText(s) })} onSelect={() => setStatus(status === s ? "" : s)} />
        ))}
        <StatTile label={t("Lessons")} value={q.data?.lessons_total ?? 0} note={t("Help videos each person should watch")} />
      </dl>

      <Card title={t("People")} sub={t("{n} shown", { n: rows.length })}>
        <div className="mx-links">
          <Field label={t("Status")}>
            <Select value={status} onChange={(e) => setStatus(e.target.value as AdoptionStatus | "")} options={[{ value: "", label: t("Any status") }, ...STATUSES.map((s) => ({ value: s, label: statusText(s) }))]} />
          </Field>
        </div>
        {rows.length === 0 ? <EmptyState heading={t("No one matches")} body={t("Clear a filter to see more people.")} /> : <DataTable columns={cols} rows={rows} rowKey={(u) => u.id} label={t("Adoption")} />}
      </Card>

      <Sheet open={!!open} onClose={() => setOpen(null)} label={open ? (open.name ?? open.email) : ""} closeLabel={t("Close")}>
        {open && (
          <div className="mx-col">
            <Facts items={[
              [t("Email"), open.email],
              [t("Role"), <Code key="r" code={open.role} description={roleText(open.role)} />],
              [t("Last sign-in"), <span key="l" title={exact(open.last_login)}>{when(open.last_login)}</span>],
              [t("Sign-ins, last {n} days", { n: days }), open.signins_30d],
              [t("Status"), <Badge key="s" tone={statusOf(TONE[open.status]).tone}>{statusText(open.status)}</Badge>],
            ]} />
            <h3>{t("Lessons not done ({n})", { n: open.lessons_not_done.length })}</h3>
            {open.lessons_not_done.length === 0 ? <p>{t("Every lesson is done.")}</p> : (
              <ul className="mx-col">{open.lessons_not_done.map((id) => <li key={id}><Code code={id} description={title(id)} /></li>)}</ul>
            )}
            {open.recently_completed.length > 0 && (
              <>
                <h3>{t("Recently completed")}</h3>
                <ul className="mx-col">{open.recently_completed.map((c) => <li key={c.id} className="mx-links"><Code code={c.id} description={title(c.id)} /><span className="mx-muted" title={exact(c.at)}>{when(c.at)}</span></li>)}</ul>
              </>
            )}
          </div>
        )}
      </Sheet>
    </Frame>
  );
}
