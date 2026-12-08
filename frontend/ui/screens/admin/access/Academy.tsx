"use client";

import { useMemo, useState } from "react";
import { Badge, Button, Card, Confirm, EmptyState, Field, GridSkeleton, Input, Select, StatTile, TabPanel, Tabs, Toggle, useTab, usePhone, useToast } from "@/ui/kit";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { useAcademyMatrix } from "@/lib/v2/academy-admin-queries";
import { cellText, matrixCsv, sendReminders, type CellStatus, type Matrix, type MatrixCell, type MatrixRow } from "@/lib/api/academy-admin";
import { relTime } from "@/lib/v2/format";
import { roleText } from "@/lib/v2/labels";
import { downloadCsv } from "@/lib/v2/grid-export";
import { t } from "@/lib/v2/i18n";
import { Frame, useAct, useCan, useSectionChat } from "../common";
import { AssignmentsTab, CatalogueTab, RemindersTab } from "./academy/Tabs";
import { UserSheet } from "./academy/UserSheet";
import { statusWord, STATUS_TONE } from "./academy/shared";
import "./academy/academy.css";

const TABS = ["completion", "assignments", "catalogue", "reminders"] as const;
const STATUSES: CellStatus[] = ["passed", "overdue", "failed", "in_progress", "not_started"];

/** Admin Academy: who has finished which course, what is assigned, the catalogue and reminders. */
export function Academy() {
  const [tab, setTab] = useTab(TABS, "completion");
  const fx = useFixture();
  const canWrite = useCan()("manage_training");
  useSectionChat("academy", t("Academy"), [t("Courses, assignments, completion and certificates.")], [t("Who is overdue on a required course?")]);
  return (
    <Frame
      slug="academy"
      title={t("Academy")}
      lead={t("Courses, assignments, completion and certificates.")}
      actions={<Button variant="secondary" href={withFixture("/admin/adoption", fx)} title={t("Go to Adoption, who signs in and does the help lessons")}>{t("Adoption")}</Button>}
    >
      <Tabs idBase="academy" label={t("Academy views")} value={tab} onChange={(id) => setTab(id as (typeof TABS)[number])}
        items={[{ id: "completion", label: t("Completion") }, { id: "assignments", label: t("Assignments") }, { id: "catalogue", label: t("Catalogue") }, { id: "reminders", label: t("Reminders") }]} />
      <TabPanel idBase="academy" value={tab} className="mx-col">
        {tab === "completion" ? <Completion canWrite={canWrite} /> : tab === "assignments" ? <AssignmentsTab canWrite={canWrite} /> : tab === "catalogue" ? <CatalogueTab /> : <RemindersTab canWrite={canWrite} />}
      </TabPanel>
    </Frame>
  );
}

function CellBadge({ c, onOpen, label }: { c: MatrixCell; onOpen: () => void; label: string }) {
  return (
    <button type="button" className="ac-cell" data-required={c.required} title={label} onClick={onOpen}>
      <Badge tone={STATUS_TONE[c.status as CellStatus] ?? "neutral"}>{cellText(c)}</Badge>
    </button>
  );
}

function Completion({ canWrite }: { canWrite: boolean }) {
  const phone = usePhone();
  const act = useAct();
  const toast = useToast();
  const [f, setF] = useState({ q: "", role: "", status: "", course: "" });
  const [reqOnly, setReqOnly] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [remind, setRemind] = useState(false);
  const query = Object.fromEntries(Object.entries(f).filter(([, v]) => v)) as Record<string, string>;
  const m = useAcademyMatrix(query);
  const all = useAcademyMatrix({});
  const data: Matrix | undefined = m.data;
  const courses = useMemo(() => (data?.courses ?? []).filter((c) => !reqOnly || data?.rows.some((r) => r.cells[c.code]?.required)), [data, reqOnly]);
  const roles = useMemo(() => [...new Map((all.data?.rows ?? []).map((r) => [r.role, r.role_label])).entries()], [all.data]);
  const tot = data?.totals;
  const cell = (r: MatrixRow, code: string) => { const c = r.cells[code]; return c && (!reqOnly || c.required) ? c : undefined; };
  const title = (r: MatrixRow, code: string, c: MatrixCell) => t("{name}, {code}: {status}. Open the details.", { name: r.name, code, status: cellText(c) });

  const exportCsv = () => data && downloadCsv("academy-completion", matrixCsv(data));
  const doRemind = async () => {
    setRemind(false);
    const r = await act.run(() => sendReminders({ only: "overdue" }), t("Reminders done"), ["academy"]);
    if (r) toast(t("{sent} reminders sent, {skipped} skipped", { sent: r.sent, skipped: r.skipped }), "good");
  };

  if (m.isLoading) return <GridSkeleton />;
  return (
    <>
      <dl className="mx-tiles">
        <StatTile label={t("Fully certified users")} value={tot?.fully_certified_users ?? 0} note={t("of {n} users", { n: tot?.users ?? 0 })} />
        <StatTile label={t("Required courses passed")} value={`${tot?.passed ?? 0} / ${tot?.required_cells ?? 0}`} bar={tot?.required_cells ? Math.round(((tot.passed) / tot.required_cells) * 100) : 0} barTone="pass" />
        <StatTile label={t("Overdue")} value={tot?.overdue ?? 0} note={t("Required and past due")} selected={f.status === "overdue"} title={t("Show only users with an overdue course")} onSelect={() => setF({ ...f, status: f.status === "overdue" ? "" : "overdue" })} />
        <StatTile label={t("Failed last attempt")} value={tot?.failed ?? 0} selected={f.status === "failed"} title={t("Show only users with a failed course")} onSelect={() => setF({ ...f, status: f.status === "failed" ? "" : "failed" })} />
        <StatTile label={t("In progress")} value={tot?.in_progress ?? 0} selected={f.status === "in_progress"} title={t("Show only users with a course in progress")} onSelect={() => setF({ ...f, status: f.status === "in_progress" ? "" : "in_progress" })} />
      </dl>
      <Card title={t("Completion")} sub={t("{n} users shown", { n: data?.rows.length ?? 0 })}
        action={<span className="mx-links">
          <Button variant="secondary" title={t("Download the matrix as a CSV file, one row per user")} onClick={exportCsv} disabled={!data?.rows.length}>{t("Export CSV")}</Button>
          {canWrite && <Button variant="primary" title={t("Remind everyone with an overdue required course")} onClick={() => setRemind(true)} disabled={!tot?.overdue}>{t("Remind overdue")}</Button>}
        </span>}>
        <div className="ac-filters">
          <Field label={t("Search")}><Input value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} placeholder={t("Name or email")} /></Field>
          <Field label={t("Role")}><Select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })} options={[{ value: "", label: t("Any role") }, ...roles.map(([k]) => ({ value: k, label: roleText(k) }))]} /></Field>
          <Field label={t("Status")}><Select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })} options={[{ value: "", label: t("Any status") }, ...STATUSES.map((s) => ({ value: s, label: statusWord(s) }))]} /></Field>
          <Field label={t("Course")}><Select value={f.course} onChange={(e) => setF({ ...f, course: e.target.value })} options={[{ value: "", label: t("Any course") }, ...(all.data?.courses ?? []).map((c) => ({ value: c.code, label: `${c.code} ${c.title}` }))]} /></Field>
          <Toggle label={t("Required only")} checked={reqOnly} onChange={setReqOnly} title={t("Hide electives and courses that are not required")} />
        </div>
        {!data?.rows.length ? <EmptyState heading={t("No users match these filters.")} body={t("Clear a filter to see more people.")} /> : phone ? (
          <div className="ac-cards">
            {data.rows.map((r) => (
              <div key={r.user_id} className="ac-card">
                <button type="button" className="ac-name ac-cell" title={t("Open the details for {name}", { name: r.name })} onClick={() => setOpen(r.user_id)}><strong>{r.name}</strong><span className="mx-muted">{roleText(r.role)}</span></button>
                <span className="mx-muted">{t("{done} of {total} required passed", { done: r.required_passed, total: r.required_total })}</span>
                <div className="ac-chips">{courses.map((c) => { const x = cell(r, c.code); return x ? <span key={c.code} className="mx-links"><span className="mx-muted">{c.code}</span><CellBadge c={x} label={title(r, c.code, x)} onOpen={() => setOpen(r.user_id)} /></span> : null; })}</div>
              </div>
            ))}
          </div>
        ) : (
          <div className="ac-scroll">
            <table className="ac-matrix" aria-label={t("Completion")}>
              <thead><tr>
                <th className="ac-s1" scope="col">{t("User")}</th><th className="ac-s2" scope="col">{t("Role")}</th><th scope="col">{t("Progress")}</th>
                {courses.map((c) => <th key={c.code} scope="col" title={`${c.code} ${c.title}`}><span className="ac-course"><span>{c.code}</span><small>{c.title}</small></span></th>)}
              </tr></thead>
              <tbody>{data.rows.map((r) => (
                <tr key={r.user_id}>
                  <td className="ac-s1"><button type="button" className="ac-cell ac-name" title={t("Open the details for {name}", { name: r.name })} onClick={() => setOpen(r.user_id)}><strong>{r.name}</strong><span className="mx-muted">{r.email}</span></button></td>
                  <td className="ac-s2">{roleText(r.role)}</td>
                  <td><span className="ac-progress"><progress value={r.required_passed} max={Math.max(1, r.required_total)} aria-label={t("{done} of {total} required passed", { done: r.required_passed, total: r.required_total })} />{t("{done} of {total}", { done: r.required_passed, total: r.required_total })}</span></td>
                  {courses.map((c) => { const x = cell(r, c.code); return <td key={c.code}>{x ? <CellBadge c={x} label={title(r, c.code, x)} onOpen={() => setOpen(r.user_id)} /> : null}</td>; })}
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
        <p className="mx-muted">{t("A dot beside a status marks a required course. Last activity: {when}", { when: data?.rows[0]?.last_activity_at ? relTime(data.rows[0].last_activity_at) : t("Never") })}</p>
      </Card>
      <UserSheet userId={open} onClose={() => setOpen(null)} canWrite={canWrite} />
      <Confirm open={remind} title={t("Remind overdue?")} confirmLabel={t("Send reminders")} cancelLabel={t("Cancel")} onConfirm={() => void doRemind()} onCancel={() => setRemind(false)}>
        <p>{t("Sends a reminder to {n} required courses that are past due. People reminded in the last 24 hours are skipped.", { n: tot?.overdue ?? 0 })}</p>
      </Confirm>
    </>
  );
}
