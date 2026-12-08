import { v2Get, v2Send } from "@/lib/api/v2/client";
import { tableCsv } from "@/lib/v2/grid-export";
import type { AuditListResponse } from "@/lib/api/audit";
import { t } from "@/lib/v2/i18n";

/** The admin side of the Academy API (api/routes/academy.py, /academy/admin/*). Reads need manage_training or view_audit, writes manage_training. */

export type CourseKind = "path" | "role" | "elective" | string;
export type CellStatus = "passed" | "overdue" | "failed" | "in_progress" | "not_started";

export interface CatalogueCourse {
  code: string; title: string; kind: CourseKind; summary: string; retired_at: string | null; version: number;
  pass_mark: number; questions_per_attempt: number; time_limit_min: number | null; published_at: string | null;
  modules: number; exam_questions: number;
  module_list: { position: number; title: string; kind: string }[]; stats: { enrolled: number; completed: number };
}
export interface Assignment {
  id: string; code: string; target_kind: "role" | "user"; role_key: string | null; user_id: string | null; required: boolean;
  due_at: string | null; due_days: number | null; created_by_label: string | null; created_at: string; revoked_at: string | null;
}
export interface NewAssignment {
  course_code: string; target_kind: "role" | "user"; role_key?: string; user_id?: string; required: boolean; due_at?: string; due_days?: number;
}
export interface MatrixCell {
  status: CellStatus | string; required: boolean; score_pct: number | null; attempts: number; due_at: string | null;
  completed_at: string | null; modules_done: number; modules_total: number;
}
export interface MatrixRow {
  user_id: string; name: string; email: string; role: string; role_label: string; last_activity_at: string | null;
  required_total: number; required_passed: number; cells: Record<string, MatrixCell>;
}
export interface Matrix {
  courses: { code: string; title: string; kind: CourseKind }[];
  totals: { users: number; required_cells: number; passed: number; in_progress: number; not_started: number; failed: number; overdue: number; fully_certified_users: number };
  rows: MatrixRow[];
}
export interface MatrixQuery { role?: string; status?: string; course?: string; q?: string }
export interface UserAttempts {
  user: { id: string; name: string; email: string; role: string };
  enrollments: { id: string; code: string; status: string; required: boolean; due_at: string | null; exam_fails: number; exam_locked_until: string | null }[];
  attempts: { id: string; course_code: string; kind: "check" | "task" | "exam" | string; module_key: string | null; attempt_no: number; started_at: string; submitted_at: string | null; duration_s: number | null; score_pct: number | null; correct: number | null; total: number | null; passed: boolean | null; status: string }[];
  certificates: { id: string; kind: string; title: string; code: string | null; serial: string; score_pct: number | null; issued_at: string; expires_at: string | null; status: string }[];
}
export interface AttemptDetail {
  id: string; user_id: string; kind: string; module_key: string | null; attempt_no: number; status: string; score_pct: number | null; passed: boolean | null;
  started_at: string; submitted_at: string | null; duration_s: number | null;
  questions: { key: string; kind: string; prompt: string; options: string[] | null; answer_given: unknown; correct_answer: unknown; correct: boolean | null; explanation: string | null }[];
}
export type ReminderOnly = "overdue" | "not_started" | "in_progress";
export interface ReminderRequest { user_ids?: string[]; course_code?: string; only: ReminderOnly }
export interface ReminderResult { sent: number; skipped: number }

const A = "/academy/admin";
export const getCatalogue = () => v2Get<{ courses: CatalogueCourse[] }>(`${A}/catalogue`);
export const getAssignments = () => v2Get<{ assignments: Assignment[] }>(`${A}/assignments`);
export const createAssignment = (b: NewAssignment) => v2Send<{ id: string; users_affected: number }>("POST", `${A}/assignments`, b);
export const deleteAssignment = (id: string) => v2Send<{ id: string; revoked: boolean; users_affected: number }>("DELETE", `${A}/assignments/${encodeURIComponent(id)}`);
export const updateAssignment = (id: string, b: { due_at?: string; due_days?: number }) => v2Send<{ id: string; users_affected: number }>("PATCH", `${A}/assignments/${encodeURIComponent(id)}`, b);
export const getMatrix = (q: MatrixQuery = {}) => v2Get<Matrix>(`${A}/matrix`, { ...q });
export const getUserAttempts = (userId: string) => v2Get<UserAttempts>(`${A}/users/${encodeURIComponent(userId)}/attempts`);
export const getAttempt = (id: string) => v2Get<AttemptDetail>(`${A}/attempts/${encodeURIComponent(id)}`);
export const sendReminders = (b: ReminderRequest) => v2Send<ReminderResult>("POST", `${A}/reminders`, b);
export const unlockEnrollment = (id: string) => v2Send<{ id: string; unlocked: boolean }>("POST", `${A}/enrollments/${encodeURIComponent(id)}/unlock`);
export const revokeCertificate = (id: string, reason: string) => v2Send<{ id: string; status: "revoked" }>("POST", `${A}/certificates/${encodeURIComponent(id)}/revoke`, { reason });
/** The reminder log is the audit trail of `academy.reminder.send`. */
export const getReminderLog = () => v2Get<AuditListResponse>("/audit", { action: "academy.reminder.send", limit: 50 });

/** Cell status, first match wins (mirrors api/services/academy.py matrix_status): passed, overdue, failed, in progress, not started. */
export function cellStatus(c: { status: string; required: boolean; due_at: string | null }, now: number = Date.now()): CellStatus {
  if (c.status === "passed") return "passed";
  if (c.required && c.due_at && Date.parse(c.due_at) < now) return "overdue";
  return c.status === "failed" || c.status === "in_progress" ? c.status : "not_started";
}

const STATUS_ORDER: CellStatus[] = ["passed", "overdue", "failed", "in_progress", "not_started"];
export const cellStatuses = STATUS_ORDER;

export function statusWord(s: string): string {
  switch (s) {
    case "passed": return t("Passed");
    case "overdue": return t("Overdue");
    case "failed": return t("Failed");
    case "in_progress": return t("In progress");
    default: return t("Not started");
  }
}

const DAY = 86_400_000;
/** The text in a matrix cell: "Passed 93", "In progress 3/7", "Not started", "Failed 67", "Overdue 5 d". */
export function cellText(c: MatrixCell, now: number = Date.now()): string {
  const w = statusWord(c.status);
  if (c.status === "passed" || c.status === "failed") return c.score_pct === null ? w : `${w} ${Math.round(c.score_pct)}`;
  if (c.status === "in_progress") return `${w} ${c.modules_done}/${c.modules_total}`;
  if (c.status === "overdue" && c.due_at) return `${w} ${Math.max(1, Math.floor((now - Date.parse(c.due_at)) / DAY))} ${t("d")}`;
  return w;
}

/** The completion matrix as CSV: one row per user, then a column per course holding its status text, with the code and title in the header. */
export function matrixCsv(m: Matrix, now: number = Date.now()): string {
  const cols = [
    { key: "name", header: t("User") }, { key: "email", header: t("Email") }, { key: "role", header: t("Role") }, { key: "role_label", header: t("Role description") },
    { key: "passed", header: t("Required passed") }, { key: "total", header: t("Required courses") },
    ...m.courses.map((c) => ({ key: c.code, header: `${c.code} ${c.title}` })),
  ];
  const rows = m.rows.map((r) => ({
    name: r.name, email: r.email, role: r.role, role_label: r.role_label, passed: r.required_passed, total: r.required_total,
    ...Object.fromEntries(m.courses.map((c) => [c.code, r.cells[c.code] ? cellText(r.cells[c.code], now) : ""])),
  }));
  return tableCsv(cols, rows);
}
