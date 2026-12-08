"use client";

import { useMemo, useState } from "react";
import { Badge, Button, Card, Code, Confirm, DataTable, EmptyState, Field, Input, Select, Sheet, StatTile, Toggle, useToast, type Column } from "@/ui/kit";
import { useAcademyAssignments, useAcademyCatalogue, useAcademyMatrix, useAcademyReminderLog } from "@/lib/v2/academy-admin-queries";
import { createAssignment, deleteAssignment, sendReminders, updateAssignment, type Assignment, type CatalogueCourse, type ReminderOnly } from "@/lib/api/academy-admin";
import { formatDate } from "@/lib/format";
import { roleText } from "@/lib/v2/labels";
import { t } from "@/lib/v2/i18n";
import { Facts, useAct } from "../../common";
import { DEFAULT_PATHS } from "./shared";

const day = (iso: string | null) => (iso ? formatDate(iso, "date") : t("None"));
const DAY = 86_400_000;

/** Every assignment, the default path per role, and a sheet to add one. */
export function AssignmentsTab({ canWrite }: { canWrite: boolean }) {
  const q = useAcademyAssignments();
  const cat = useAcademyCatalogue();
  const people = useAcademyMatrix({});
  const act = useAct();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [dueFor, setDueFor] = useState<{ id: string; code: string; value: string } | null>(null);
  const [f, setF] = useState({ course: "", kind: "role", role: "", user: "", required: true, date: "", days: "" });
  const titles = useMemo(() => new Map((cat.data?.courses ?? []).map((c) => [c.code, c.title])), [cat.data]);
  const roles = useMemo(() => [...new Map((people.data?.rows ?? []).map((r) => [r.role, r.role_label])).entries()], [people.data]);
  const target = (a: Assignment) => (a.target_kind === "role" ? roleText(a.role_key ?? "") : (people.data?.rows.find((r) => r.user_id === a.user_id)?.name ?? a.user_id ?? ""));
  const cols: Column<Assignment>[] = [
    { key: "code", label: t("Course"), render: (a) => <Code code={a.code} description={titles.get(a.code) ?? ""} />, sort: (a) => a.code },
    { key: "target", label: t("Target"), render: (a) => `${a.target_kind === "role" ? t("Role") : t("User")}: ${target(a)}`, sort: target },
    { key: "required", label: t("Required"), render: (a) => <Badge tone={a.required ? "info" : "neutral"}>{a.required ? t("Required") : t("Elective")}</Badge>, sort: (a) => Number(a.required) },
    { key: "due", label: t("Due"), render: (a) => (a.due_at ? day(a.due_at) : a.due_days ? t("{n} days after assignment", { n: a.due_days }) : t("None")), sort: (a) => a.due_at ?? "" },
    { key: "created_by_label", label: t("Assigned by"), render: (a) => a.created_by_label ?? t("None") },
    { key: "created_at", label: t("Created"), render: (a) => day(a.created_at), sort: (a) => a.created_at },
    ...(canWrite ? [{ key: "remove", label: t("Remove"), render: (a: Assignment) => (
      <span className="mx-links">
        <Button variant="ghost" title={t("Change the due date of {code}", { code: a.code })} disabled={act.busy} onClick={() => setDueFor({ id: a.id, code: a.code, value: a.due_at?.slice(0, 10) ?? "" })}>{t("Set due date")}</Button>
        <Button variant="ghost" title={t("Remove the assignment of {code}", { code: a.code })} disabled={act.busy} onClick={() => void act.run(() => deleteAssignment(a.id), t("Assignment removed"), ["academy"]).then((r) => r && toast(t("{n} people affected", { n: r.users_affected }), "info"))}>{t("Remove")}</Button>
      </span>) }] : []),
  ];
  const valid = !!f.course && (f.kind === "role" ? !!f.role : !!f.user);
  const submit = async () => {
    const r = await act.run(() => createAssignment({ course_code: f.course, target_kind: f.kind as "role" | "user", ...(f.kind === "role" ? { role_key: f.role } : { user_id: f.user }), required: f.required, ...(f.date ? { due_at: f.date } : f.days ? { due_days: Number(f.days) } : {}) }), t("Assignment created"), ["academy"]);
    if (r) { setOpen(false); toast(t("{n} people affected", { n: r.users_affected }), "info"); }
  };
  return (
    <>
      <Confirm open={!!dueFor} title={t("Set due date")} confirmLabel={t("Set due date")} cancelLabel={t("Cancel")} onCancel={() => setDueFor(null)}
        onConfirm={() => { const x = dueFor; setDueFor(null); if (x && x.value) void act.run(() => updateAssignment(x.id, { due_at: x.value }), t("Due date set"), ["academy"]).then((r) => r && toast(t("{n} people affected", { n: r.users_affected }), "info")); }}>
        <Field label={t("Due date")}><Input type="date" value={dueFor?.value ?? ""} onChange={(e) => setDueFor(dueFor && { ...dueFor, value: e.target.value })} /></Field>
      </Confirm>
      <Card title={t("Default path by role")} sub={t("Every role starts with the first two courses, then its own.")}>
        <ul className="mx-col">{DEFAULT_PATHS.map(([role, codes]) => (
          <li key={role} className="ac-chips"><strong>{roleText(role)}</strong>{codes.map((c) => <Code key={c} code={c} description={titles.get(c) ?? ""} />)}</li>
        ))}</ul>
      </Card>
      <Card title={t("Assignments")} action={canWrite && <Button variant="primary" title={t("Assign a course to a role or a person")} onClick={() => setOpen(true)}>{t("New assignment")}</Button>}>
        {(q.data?.assignments ?? []).length === 0 ? <EmptyState heading={t("No assignments yet.")} body={t("The default path still applies to every role.")} />
          : <DataTable<Assignment> label={t("Assignments")} columns={cols} rows={q.data?.assignments ?? []} rowKey={(a) => a.id} height={320} />}
      </Card>
      <Sheet open={open} onClose={() => setOpen(false)} label={t("New assignment")} closeLabel={t("Close")}>
        <div className="ac-form">
          <Field label={t("Course")}><Select value={f.course} onChange={(e) => setF({ ...f, course: e.target.value })} options={[{ value: "", label: t("Choose a course") }, ...(cat.data?.courses ?? []).map((c) => ({ value: c.code, label: `${c.code} ${c.title}` }))]} /></Field>
          <Field label={t("Assign to")}><Select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })} options={[{ value: "role", label: t("A role") }, { value: "user", label: t("One person") }]} /></Field>
          {f.kind === "role"
            ? <Field label={t("Role")}><Select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })} options={[{ value: "", label: t("Choose a role") }, ...roles.map(([k]) => ({ value: k, label: roleText(k) }))]} /></Field>
            : <Field label={t("Person")}><Select value={f.user} onChange={(e) => setF({ ...f, user: e.target.value })} options={[{ value: "", label: t("Choose a person") }, ...(people.data?.rows ?? []).map((r) => ({ value: r.user_id, label: r.name }))]} /></Field>}
          <Toggle label={t("Required")} checked={f.required} onChange={(v) => setF({ ...f, required: v })} title={t("A required course counts toward completion and reminders")} />
          <Field label={t("Due date")}><Input type="date" value={f.date} onChange={(e) => setF({ ...f, date: e.target.value, days: "" })} /></Field>
          <Field label={t("Or days after assignment")}><Input type="number" min={1} value={f.days} onChange={(e) => setF({ ...f, days: e.target.value, date: "" })} /></Field>
          <Button variant="primary" title={t("Create this assignment")} disabled={!valid || act.busy} onClick={() => void submit()}>{t("Create assignment")}</Button>
        </div>
      </Sheet>
    </>
  );
}

/** Every course: what it is, how long, how it is marked. Opens a sheet. */
export function CatalogueTab() {
  const q = useAcademyCatalogue();
  const [open, setOpen] = useState<CatalogueCourse | null>(null);
  const cols: Column<CatalogueCourse>[] = [
    { key: "code", label: t("Course"), render: (c) => <Code code={c.code} description={c.title} />, sort: (c) => c.code },
    { key: "kind", label: t("Kind"), render: (c) => <Badge tone="neutral">{c.kind}</Badge> },
    { key: "modules", label: t("Modules"), align: "end", sort: (c) => c.modules },
    { key: "exam_questions", label: t("Assessment questions"), align: "end", sort: (c) => c.exam_questions },
    { key: "pass_mark", label: t("Pass mark"), align: "end", render: (c) => `${c.pass_mark}`, sort: (c) => c.pass_mark },
    { key: "version", label: t("Version"), align: "end", sort: (c) => c.version },
    { key: "published_at", label: t("Published"), render: (c) => day(c.published_at), sort: (c) => c.published_at ?? "" },
  ];
  return (
    <Card title={t("Catalogue")} sub={t("{n} courses", { n: q.data?.courses.length ?? 0 })}>
      <DataTable<CatalogueCourse> label={t("Catalogue")} columns={cols} rows={q.data?.courses ?? []} rowKey={(c) => c.code} onSelect={setOpen} height={420} />
      <Sheet open={!!open} onClose={() => setOpen(null)} label={open ? `${open.code} ${open.title}` : ""} closeLabel={t("Close")}>
        {open && (
          <div className="mx-col">
            <p>{open.summary}</p>
            <Facts items={[
              [t("Modules"), open.modules], [t("Assessment questions"), open.exam_questions], [t("Questions per attempt"), open.questions_per_attempt],
              [t("Pass mark"), open.pass_mark], [t("Time limit"), open.time_limit_min ? `${open.time_limit_min} ${t("min")}` : t("None")], [t("Version"), open.version],
              [t("Enrolled"), open.stats.enrolled], [t("Completed"), open.stats.completed],
            ]} />
            <ol className="mx-col" aria-label={t("Modules")}>{open.module_list.map((m) => <li key={m.position}>{m.position}. {m.title} <Badge tone="neutral">{m.kind}</Badge></li>)}</ol>
          </div>
        )}
      </Sheet>
    </Card>
  );
}

const ONLY: ReminderOnly[] = ["overdue", "not_started", "in_progress"];
const onlyWord = (o: string) => (o === "overdue" ? t("Overdue") : o === "not_started" ? t("Not started") : t("In progress"));

/** Send reminders now, and read the log of reminders sent. */
export function RemindersTab({ canWrite }: { canWrite: boolean }) {
  const log = useAcademyReminderLog();
  const m = useAcademyMatrix({});
  const act = useAct();
  const toast = useToast();
  const [only, setOnly] = useState<ReminderOnly>("overdue");
  const [course, setCourse] = useState("");
  const rows = m.data?.rows ?? [];
  const entries = log.data?.entries ?? [];
  const [now] = useState(() => Date.now());
  const sent30 = entries.filter((e) => now - Date.parse(e.created_at) < 30 * DAY).reduce((n, e) => n + Number((e.after_json as { sent?: number } | null)?.sent ?? 0), 0);
  const cells = rows.flatMap((r) => Object.entries(r.cells).filter(([k, c]) => c.required && c.status !== "passed" && (!course || k === course)).map(([, c]) => c));
  const due7 = cells.filter((c) => c.due_at && Date.parse(c.due_at) >= now && Date.parse(c.due_at) - now <= 7 * DAY).length;
  const target = cells.filter((c) => c.status === only).length;
  type L = (typeof entries)[number];
  const aj = (e: L) => (e.after_json ?? {}) as { only?: string; course?: string | null; sent?: number; skipped?: number };
  const cols: Column<L>[] = [
    { key: "created_at", label: t("When"), render: (e) => formatDate(e.created_at, "datetime"), sort: (e) => e.created_at },
    { key: "actor_email", label: t("Sent by"), render: (e) => e.actor_email ?? t("None") },
    { key: "scope", label: t("Scope"), render: (e) => `${onlyWord(aj(e).only ?? "")}${aj(e).course ? `, ${aj(e).course}` : ""}` },
    { key: "sent", label: t("Sent"), align: "end", render: (e) => aj(e).sent ?? 0, sort: (e) => aj(e).sent ?? 0 },
    { key: "skipped", label: t("Skipped"), align: "end", render: (e) => aj(e).skipped ?? 0, sort: (e) => aj(e).skipped ?? 0 },
  ];
  const send = async () => {
    const r = await act.run(() => sendReminders({ only, ...(course ? { course_code: course } : {}) }), t("Reminders done"), ["academy"]);
    if (r) toast(t("{sent} reminders sent, {skipped} skipped", { sent: r.sent, skipped: r.skipped }), "good");
  };
  return (
    <>
      <dl className="mx-tiles">
        <StatTile label={t("Sent in the last 30 days")} value={sent30} />
        <StatTile label={t("Overdue now")} value={m.data?.totals.overdue ?? 0} />
        <StatTile label={t("Due in 7 days")} value={due7} />
      </dl>
      {canWrite && (
        <Card title={t("Send reminders")} sub={t("People reminded in the last 24 hours are skipped.")}>
          <div className="ac-form">
            <Field label={t("Who")}><Select value={only} onChange={(e) => setOnly(e.target.value as ReminderOnly)} options={ONLY.map((o) => ({ value: o, label: onlyWord(o) }))} /></Field>
            <Field label={t("Course")}><Select value={course} onChange={(e) => setCourse(e.target.value)} options={[{ value: "", label: t("Any course") }, ...(m.data?.courses ?? []).map((c) => ({ value: c.code, label: `${c.code} ${c.title}` }))]} /></Field>
            <p className="mx-muted">{t("{n} required courses match.", { n: target })}</p>
            <Button variant="primary" title={t("Send a reminder to everyone who matches")} disabled={act.busy || target === 0} onClick={() => void send()}>{t("Send reminders")}</Button>
          </div>
        </Card>
      )}
      <Card title={t("Reminder log")}>
        {entries.length === 0 ? <EmptyState heading={t("No reminders sent yet.")} body={t("Reminders you send show here.")} /> : <DataTable<L> label={t("Reminder log")} columns={cols} rows={entries} rowKey={(e) => e.id} height={280} />}
      </Card>
      <Card title={t("Daily schedule")}>
        <ul className="mx-col">
          <li>{t("Expires certificates that are past their date.")}</li>
          <li>{t("Notifies the owner 30 days before a certificate expires.")}</li>
          <li>{t("Reminds a learner with a required course due in 7 days, due today, and every 7 days when overdue. At most one reminder per course every 24 hours.")}</li>
          <li>{t("Closes assessment attempts left open.")}</li>
        </ul>
      </Card>
    </>
  );
}
