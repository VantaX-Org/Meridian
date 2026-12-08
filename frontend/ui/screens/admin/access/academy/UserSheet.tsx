"use client";

import { useState } from "react";
import { Badge, Button, Code, Confirm, DataTable, EmptyState, Field, Input, Sheet, TabPanel, Tabs, type Column } from "@/ui/kit";
import { useAcademyAttempt, useAcademyUser } from "@/lib/v2/academy-admin-queries";
import { certificatePdfUrl } from "@/lib/api/v2/academy";
import { createAssignment, revokeCertificate, sendReminders, unlockEnrollment, type UserAttempts } from "@/lib/api/academy-admin";
import { formatDate } from "@/lib/format";
import { roleText } from "@/lib/v2/labels";
import { t } from "@/lib/v2/i18n";
import { Facts, useAct } from "../../common";
import { STATUS_TONE, statusWord, type Tone } from "./shared";

type Att = UserAttempts["attempts"][number];
const day = (iso: string | null) => (iso ? formatDate(iso, "date") : t("None"));

/** One learner: their courses, attempts with answers, and certificates. Writes only for manage_training. */
export function UserSheet({ userId, onClose, canWrite }: { userId: string | null; onClose: () => void; canWrite: boolean }) {
  const q = useAcademyUser(userId);
  const act = useAct();
  const [tab, setTab] = useState("courses");
  const [attempt, setAttempt] = useState<string | null>(null);
  const [due, setDue] = useState<{ code: string; value: string } | null>(null);
  const [revoke, setRevoke] = useState<{ id: string; reason: string } | null>(null);
  const d = q.data;
  const detail = useAcademyAttempt(attempt);

  const attemptCols: Column<Att>[] = [
    { key: "started_at", label: t("When"), render: (a) => day(a.started_at), sort: (a) => a.started_at },
    { key: "course_code", label: t("Course"), render: (a) => <Code code={a.course_code} description={a.kind === "exam" ? t("Final assessment") : (a.module_key ?? "")} /> },
    { key: "kind", label: t("Kind") },
    { key: "module_key", label: t("Module"), render: (a) => a.module_key ?? t("None") },
    { key: "attempt_no", label: t("Attempt"), align: "end", sort: (a) => a.attempt_no },
    { key: "score_pct", label: t("Score"), align: "end", render: (a) => (a.score_pct === null ? t("None") : `${Math.round(a.score_pct)}`), sort: (a) => a.score_pct ?? -1 },
    { key: "passed", label: t("Result"), render: (a) => <Badge tone={a.passed ? "go" : "stop"}>{a.passed ? t("Passed") : t("Failed")}</Badge> },
    { key: "duration_s", label: t("Duration"), align: "end", render: (a) => `${Math.round((a.duration_s ?? 0) / 60)} ${t("min")}`, sort: (a) => a.duration_s ?? 0 },
  ];

  return (
    <Sheet open={!!userId} onClose={onClose} label={d?.user.name ?? ""} closeLabel={t("Close")}>
      {!d ? null : (
        <div className="mx-col">
          <Facts items={[
            [t("Path"), <Code key="p" code={d.user.role} description={roleText(d.user.role)} />],
            [t("Email"), d.user.email],
          ]} />
          <Tabs idBase="acu" label={t("Learner views")} value={tab} onChange={setTab}
            items={[{ id: "courses", label: t("Courses") }, { id: "attempts", label: t("Attempts") }, { id: "certs", label: t("Certificates") }]} />
          <TabPanel idBase="acu" value={tab} className="mx-col">
            {tab === "courses" && (d.enrollments.length === 0 ? <EmptyState heading={t("No courses assigned.")} body={t("Assign a course from the Assignments tab.")} /> : (
              <ul className="mx-col">{d.enrollments.map((e) => (
                <li key={e.id} className="mx-links">
                  <Code code={e.code} description={e.required ? t("Required") : t("Elective")} />
                  <Badge tone={STATUS_TONE[e.status as keyof typeof STATUS_TONE] ?? "neutral"}>{statusWord(e.status)}</Badge>
                  <span className="mx-muted">{t("Due {date}", { date: day(e.due_at) })}</span>
                  {canWrite && <>
                    {e.exam_locked_until && <Button variant="secondary" title={t("Let this person retake the final assessment now")} disabled={act.busy} onClick={() => void act.run(() => unlockEnrollment(e.id), t("Assessment unlocked"), ["academy"])}>{t("Reopen assessment")}</Button>}
                    <Button variant="secondary" title={t("Set a due date for this person")} onClick={() => setDue({ code: e.code, value: "" })}>{t("Set due date")}</Button>
                    <Button variant="secondary" title={t("Send this person a reminder for this course")} disabled={act.busy} onClick={() => void act.run(() => sendReminders({ user_ids: [d.user.id], course_code: e.code, only: "overdue" }), t("Reminder sent"), ["academy"])}>{t("Remind")}</Button>
                  </>}
                </li>
              ))}</ul>
            ))}
            {tab === "attempts" && (attempt ? (
              <div className="mx-col">
                <Button variant="secondary" title={t("Back to the list of attempts")} onClick={() => setAttempt(null)}>{t("Back to attempts")}</Button>
                {(detail.data?.questions ?? []).map((qn) => (
                  <div key={qn.key} className="ac-q" data-ok={qn.correct}>
                    <strong>{qn.prompt}</strong>
                    <span>{t("Answer given: {a}", { a: String(qn.answer_given ?? t("None")) })}</span>
                    {!qn.correct && <span>{t("Correct answer: {a}", { a: String(qn.correct_answer ?? t("None")) })}</span>}
                    <Badge tone={qn.correct ? "go" : "stop"}>{qn.correct ? t("Correct") : t("Wrong")}</Badge>
                    {qn.explanation && <span className="mx-muted">{qn.explanation}</span>}
                  </div>
                ))}
              </div>
            ) : (
              <DataTable<Att> label={t("Attempts")} columns={attemptCols} rows={d.attempts} rowKey={(a) => a.id} onSelect={(a) => setAttempt(a.id)} height={280} />
            ))}
            {tab === "certs" && (d.certificates.length === 0 ? <EmptyState heading={t("No certificates yet.")} body={t("A certificate is issued when a course is passed.")} /> : (
              <ul className="mx-col">{d.certificates.map((c) => (
                <li key={c.id} className="mx-links">
                  <Code code={c.code ?? ""} description={c.title ?? ""} />
                  <Badge tone={(c.status === "valid" ? "go" : "stop") as Tone}>{c.status === "valid" ? t("Valid") : t("Revoked")}</Badge>
                  <span className="mx-muted">{t("Issued {date}", { date: day(c.issued_at) })}</span>
                  <Button variant="ghost" onClick={() => window.open(certificatePdfUrl(c.id), "_blank", "noopener")} title={t("Download this certificate as a PDF")}>{t("Download PDF")}</Button>
                  <Button variant="ghost" href={`/certificate/${encodeURIComponent(c.serial)}`} title={t("Open the page that checks this certificate")}>{t("Learner preview")}</Button>
                  {canWrite && c.status === "valid" && <Button title={t("Revoke this certificate and say why")} onClick={() => setRevoke({ id: c.id, reason: "" })}>{t("Revoke")}</Button>}
                </li>
              ))}</ul>
            ))}
          </TabPanel>
          <Confirm open={!!due} title={t("Set due date")} confirmLabel={t("Set due date")} cancelLabel={t("Cancel")} onCancel={() => setDue(null)}
            onConfirm={() => { const x = due; setDue(null); if (x && x.value) void act.run(() => createAssignment({ course_code: x.code, target_kind: "user", user_id: d.user.id, required: true, due_at: x.value }), t("Due date set"), ["academy"]); }}>
            <Field label={t("Due date")}><Input type="date" value={due?.value ?? ""} onChange={(e) => setDue(due && { ...due, value: e.target.value })} /></Field>
          </Confirm>
          <Confirm open={!!revoke} danger title={t("Revoke certificate?")} confirmLabel={t("Revoke")} cancelLabel={t("Cancel")} onCancel={() => setRevoke(null)}
            onConfirm={() => { const x = revoke; if (x && x.reason.trim().length >= 10) { setRevoke(null); void act.run(() => revokeCertificate(x.id, x.reason.trim()), t("Certificate revoked"), ["academy"]); } }}>
            <Field label={t("Reason")} hint={t("At least 10 characters.")}><Input value={revoke?.reason ?? ""} onChange={(e) => setRevoke(revoke && { ...revoke, reason: e.target.value })} /></Field>
          </Confirm>
        </div>
      )}
    </Sheet>
  );
}
