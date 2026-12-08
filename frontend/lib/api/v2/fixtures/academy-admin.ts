import type { AuditEntry } from "@/lib/api/audit";
import type { Assignment, AttemptDetail, CatalogueCourse, Matrix, MatrixCell, MatrixRow, NewAssignment, ReminderRequest, UserAttempts } from "@/lib/api/academy-admin";
import { cellStatus } from "@/lib/api/academy-admin";

/** Fixture answers for /academy/admin/* (admin Academy section). Demo personas only. State is in memory, so a write shows on the next read. */
export const NONE_ACADEMY = Symbol("no-academy-admin-fixture");

const NOW = Date.parse("2026-12-09T08:00:00Z");
const DAY = 86_400_000;
const iso = (offsetDays: number) => new Date(NOW + offsetDays * DAY).toISOString();

const COURSES: [string, string, string, number, number][] = [
  ["MER-101", "Meridian essentials", "foundation", 6, 15], ["MER-102", "Data protection and safe working", "foundation", 4, 10],
  ["VWR-110", "Reading reports", "role", 3, 10], ["STW-201", "Cleaning data: the steward's cycle", "role", 7, 15],
  ["STW-202", "Rules for stewards", "role", 5, 15], ["STW-203", "Golden records and duplicates", "role", 5, 15],
  ["ENH-210", "Proposing fixes as a data enhancer", "role", 5, 15], ["CAP-220", "Raising change requests", "role", 4, 10],
  ["OWN-230", "Approving changes", "role", 5, 15], ["LEAD-240", "Running the programme", "role", 6, 15],
  ["ANA-250", "Analysing data quality", "role", 5, 15], ["PRO-260", "Process discovery", "role", 5, 15],
  ["BAS-270", "Connecting and operating SAP systems", "role", 6, 15], ["AUD-280", "Auditing Meridian", "role", 5, 15],
  ["ADM-290", "Administering: people and access", "role", 5, 15], ["ADM-291", "Administering: tenant and operations", "role", 6, 15],
  ["MIG-300", "Migration: move and load", "elective", 5, 15], ["OBJ-310", "Object depth", "elective", 4, 10],
];
const MODULES = new Map(COURSES.map((c) => [c[0], c[3]]));
const TITLES = new Map(COURSES.map((c) => [c[0], c[1]]));

const PEOPLE: [string, string, string, string][] = [
  ["u-demo-1", "Demo Steward", "data_steward", "Data steward"], ["u-demo-2", "Demo Owner", "data_owner", "Data owner"],
  ["u-demo-3", "Demo Analyst", "analyst", "Analyst"], ["u-demo-4", "Demo Auditor", "auditor", "Auditor"],
  ["u-demo-5", "Demo Basis", "sap_basis", "SAP Basis"], ["u-demo-6", "Demo Lead", "programme_lead", "Programme lead"],
  ["u-demo-7", "Demo Viewer", "viewer", "Viewer"], ["u-demo-8", "Demo Capturer", "data_capturer", "Data capturer"],
];
const email = (name: string) => `${name.toLowerCase().replace(/ /g, ".")}@demo.test`;

/** Per person: course, status, score, attempts, modules done, plus a due offset in days (negative is past). */
const SEED: Record<string, [string, MatrixCell["status"], number | null, number, number, number][]> = {
  "u-demo-1": [["MER-101", "passed", 93, 1, 6, -20], ["MER-102", "passed", 88, 1, 4, -20], ["STW-201", "in_progress", null, 0, 3, 10], ["STW-202", "failed", 67, 2, 5, 6], ["STW-203", "not_started", null, 0, 0, 25]],
  "u-demo-2": [["MER-101", "passed", 90, 1, 6, -20], ["MER-102", "in_progress", null, 0, 2, -5], ["OWN-230", "not_started", null, 0, 0, 14]],
  "u-demo-3": [["MER-101", "passed", 96, 1, 6, -20], ["MER-102", "passed", 91, 1, 4, -20], ["ANA-250", "passed", 85, 1, 5, -3]],
  "u-demo-4": [["MER-101", "not_started", null, 0, 0, -9], ["MER-102", "not_started", null, 0, 0, -9], ["AUD-280", "not_started", null, 0, 0, 5]],
  "u-demo-5": [["MER-101", "in_progress", null, 0, 4, 12], ["MER-102", "not_started", null, 0, 0, 12], ["BAS-270", "not_started", null, 0, 0, 30]],
  "u-demo-6": [["MER-101", "passed", 100, 1, 6, -30], ["MER-102", "passed", 95, 1, 4, -30], ["LEAD-240", "passed", 89, 1, 6, -10], ["MIG-300", "passed", 92, 1, 5, -2]],
  "u-demo-7": [["MER-101", "passed", 80, 2, 6, -15], ["MER-102", "passed", 82, 1, 4, -15], ["VWR-110", "in_progress", null, 0, 1, 7]],
  "u-demo-8": [["MER-101", "failed", 60, 1, 6, 3], ["MER-102", "not_started", null, 0, 0, 3], ["CAP-220", "not_started", null, 0, 0, 20]],
};

interface State { cells: Record<string, Record<string, MatrixCell>>; assignments: Assignment[]; reminded: Set<string>; log: AuditEntry[]; locked: Set<string>; revokedCerts: Set<string> }
let S: State = fresh();

function fresh(): State {
  const cells: State["cells"] = {};
  for (const [uid, list] of Object.entries(SEED)) {
    cells[uid] = {};
    for (const [code, status, score, attempts, done, due] of list) {
      cells[uid][code] = { status, required: !["MIG-300", "OBJ-310"].includes(code), score_pct: score, attempts, due_at: iso(due), completed_at: status === "passed" ? iso(due - 7) : null, modules_done: done, modules_total: MODULES.get(code) ?? 5 };
      cells[uid][code].status = cellStatus(cells[uid][code], NOW);
    }
  }
  const asg = (id: string, code: string, role: string, due_days: number, by = "Demo Admin"): Assignment => ({ id, code, target_kind: "role", role_key: role, user_id: null, required: true, due_at: null, due_days, created_by_label: by, created_at: iso(-40), revoked_at: null });
  return {
    cells, reminded: new Set(), locked: new Set(["e-u-demo-1-STW-202"]), revokedCerts: new Set(),
    assignments: [asg("a-1", "MER-101", "data_steward", 30), asg("a-2", "STW-201", "data_steward", 60), asg("a-3", "OWN-230", "data_owner", 45), asg("a-4", "AUD-280", "auditor", 30)],
    log: [{ id: "l-1", actor_user_id: "u-demo-9", actor_email: "admin@demo.test", action: "academy.reminder.send", entity_type: "academy", entity_id: null, method: "POST", path: "/api/v1/academy/admin/reminders", status_code: 200, ip: null, user_agent: null, before_json: null, after_json: { only: "overdue", course: null, sent: 3, skipped: 1 }, created_at: iso(-4) }],
  };
}
export function resetAcademyAdminFixture(): void { S = fresh(); }

function rowOf(uid: string): MatrixRow {
  const p = PEOPLE.find((x) => x[0] === uid) as [string, string, string, string];
  const cells = S.cells[uid] ?? {};
  const req = Object.values(cells).filter((c) => c.required);
  return { user_id: uid, name: p[1], email: email(p[1]), role: p[2], role_label: p[3], last_activity_at: iso(-((uid.charCodeAt(7) % 5) + 1)), required_total: req.length, required_passed: req.filter((c) => c.status === "passed").length, cells };
}

function matrix(params: Record<string, unknown>): Matrix {
  const q = String(params.q ?? "").toLowerCase();
  let rows = PEOPLE.map((p) => rowOf(p[0]));
  if (params.role) rows = rows.filter((r) => r.role === params.role);
  if (q) rows = rows.filter((r) => `${r.name} ${r.email}`.toLowerCase().includes(q));
  if (params.course) rows = rows.filter((r) => r.cells[String(params.course)]);
  if (params.status) rows = rows.filter((r) => Object.values(r.cells).some((c) => c.status === params.status));
  const req = rows.flatMap((r) => Object.values(r.cells).filter((c) => c.required));
  const n = (s: string) => req.filter((c) => c.status === s).length;
  const codes = new Set(rows.flatMap((r) => Object.keys(r.cells)));
  return {
    courses: COURSES.filter((c) => !params.course ? codes.has(c[0]) : c[0] === params.course).map((c) => ({ code: c[0], title: c[1], kind: c[2] })),
    totals: { users: rows.length, required_cells: req.length, passed: n("passed"), in_progress: n("in_progress"), not_started: n("not_started"), failed: n("failed"), overdue: n("overdue"), fully_certified_users: rows.filter((r) => r.required_total > 0 && r.required_total === r.required_passed).length },
    rows,
  };
}

function attempts(uid: string): UserAttempts {
  const r = rowOf(uid);
  const out: UserAttempts = { user: { id: uid, name: r.name, email: r.email, role: r.role }, enrollments: [], attempts: [], certificates: [] };
  for (const [code, c] of Object.entries(r.cells)) {
    out.enrollments.push({ id: `e-${uid}-${code}`, code, status: c.status, required: c.required, due_at: c.due_at, exam_fails: c.status === "failed" ? c.attempts : 0, exam_locked_until: S.locked.has(`e-${uid}-${code}`) ? iso(1) : null });
    for (let i = 1; i <= c.attempts; i++) {
      const ok = c.status === "passed" && i === c.attempts;
      out.attempts.push({ id: `t-${uid}-${code}-${i}`, course_code: code, kind: "exam", module_key: null, attempt_no: i, started_at: iso(-12 + i), submitted_at: iso(-12 + i), duration_s: 900 + i * 60, score_pct: ok ? c.score_pct : (c.score_pct ?? 60) - 10 * (c.attempts - i), correct: ok ? 14 : 9, total: 15, passed: ok, status: "submitted" });
    }
    if (c.modules_done > 0) out.attempts.push({ id: `t-${uid}-${code}-m`, course_code: code, kind: "check", module_key: `${code.toLowerCase()}-01`, attempt_no: 1, started_at: iso(-14), submitted_at: iso(-14), duration_s: 240, score_pct: 100, correct: 4, total: 4, passed: true, status: "submitted" });
    if (c.status === "passed" && !S.revokedCerts.has(`c-${uid}-${code}`)) out.certificates.push({ id: `c-${uid}-${code}`, kind: "course", title: TITLES.get(code) ?? code, code, serial: `MER-${code}-${uid.slice(-1)}001`, score_pct: c.score_pct, issued_at: c.completed_at ?? iso(-30), expires_at: iso(700), status: "valid" });
  }
  return out;
}

function attempt(id: string): AttemptDetail {
  const [, uid, code, no] = /^t-(.+?)-([A-Z]+-\d+)-(\d+|m)$/.exec(id) ?? [];
  const a = attempts(String(uid ?? "u-demo-1")).attempts.find((x) => x.id === id) ?? attempts("u-demo-1").attempts[0];
  void code; void no;
  return {
    id: a.id, user_id: String(uid ?? "u-demo-1"), kind: a.kind, module_key: a.module_key, attempt_no: a.attempt_no, status: a.status, score_pct: a.score_pct, passed: a.passed, started_at: a.started_at, submitted_at: a.submitted_at, duration_s: a.duration_s,
    questions: [
      { key: "q1", kind: "single", prompt: "Which step comes first in the cleaning cycle?", options: ["Pull", "Clean", "Upload"], answer_given: "Pull", correct_answer: "Pull", correct: true, explanation: "Every cycle starts with a pull of the current data." },
      { key: "q2", kind: "single", prompt: "Who can approve a change request?", options: ["Any viewer", "The data owner"], answer_given: "Any viewer", correct_answer: "The data owner", correct: false, explanation: "Only the data owner approves." },
    ],
  };
}

function reminderTargets(b: ReminderRequest): string[] {
  const out: string[] = [];
  for (const p of PEOPLE) {
    if (b.user_ids && !b.user_ids.includes(p[0])) continue;
    for (const [code, c] of Object.entries(S.cells[p[0]] ?? {})) {
      if (b.course_code && b.course_code !== code) continue;
      if (c.status === b.only) out.push(`${p[0]}:${code}`);
    }
  }
  return out;
}

function affected(b: NewAssignment): string[] {
  return PEOPLE.filter((p) => (b.target_kind === "role" ? p[2] === b.role_key : p[0] === b.user_id)).map((p) => p[0]);
}

export function academyAdminRead(path: string, params: Record<string, unknown>): unknown {
  if (path === "/audit" && String(params.action ?? "").startsWith("academy.reminder")) return { entries: S.log, total: S.log.length, limit: 50, offset: 0 };
  if (!path.startsWith("/academy/admin/")) return NONE_ACADEMY;
  const p = path.slice("/academy/admin".length);
  if (p === "/catalogue") return { courses: COURSES.map((c): CatalogueCourse => ({ code: c[0], title: c[1], kind: c[2], summary: `${c[1]}, ${c[3]} modules.`, retired_at: null, version: 1, pass_mark: 80, questions_per_attempt: c[4], time_limit_min: c[4] > 10 ? 30 : 20, published_at: iso(-90), modules: c[3], exam_questions: c[4] * 2, module_list: Array.from({ length: c[3] }, (_, i) => ({ position: i + 1, title: `${c[1]}, part ${i + 1}`, kind: "lesson" })), stats: { enrolled: 12, completed: 7 } })) };
  if (p === "/assignments") return { assignments: S.assignments.filter((a) => !a.revoked_at) };
  if (p === "/matrix") return matrix(params);
  const u = /^\/users\/([^/]+)\/attempts$/.exec(p);
  if (u) return attempts(decodeURIComponent(u[1]));
  const a = /^\/attempts\/([^/]+)$/.exec(p);
  if (a) return attempt(decodeURIComponent(a[1]));
  return NONE_ACADEMY;
}

export function academyAdminWrite(method: string, path: string, body: unknown): unknown {
  if (!path.startsWith("/academy/admin/")) return NONE_ACADEMY;
  const p = path.slice("/academy/admin".length);
  if (method === "POST" && p === "/assignments") {
    const b = body as NewAssignment;
    const ids = affected(b);
    S.assignments.push({ id: `a-${S.assignments.length + 1}-${Date.now() % 1000}`, code: b.course_code, target_kind: b.target_kind, role_key: b.role_key ?? null, user_id: b.user_id ?? null, required: b.required, due_at: b.due_at ?? null, due_days: b.due_days ?? null, created_by_label: "Demo Admin", created_at: new Date().toISOString(), revoked_at: null });
    for (const uid of ids) S.cells[uid] ??= {};
    for (const uid of ids) S.cells[uid][b.course_code] ??= { status: "not_started", required: b.required, score_pct: null, attempts: 0, due_at: b.due_at ?? (b.due_days ? iso(b.due_days) : null), completed_at: null, modules_done: 0, modules_total: MODULES.get(b.course_code) ?? 5 };
    return { id: S.assignments[S.assignments.length - 1].id, users_affected: ids.length };
  }
  const d = /^\/assignments\/([^/]+)$/.exec(p);
  if (method === "DELETE" && d) {
    const a = S.assignments.find((x) => x.id === decodeURIComponent(d[1]));
    if (a) a.revoked_at = new Date().toISOString();
    return { id: d[1], revoked: true, users_affected: a ? affected({ course_code: a.code, target_kind: a.target_kind, role_key: a.role_key ?? undefined, user_id: a.user_id ?? undefined, required: a.required }).length : 0 };
  }
  if (method === "PATCH" && d) {
    const a = S.assignments.find((x) => x.id === decodeURIComponent(d[1]) && !x.revoked_at);
    if (!a) throw new Error("assignment_not_found");
    const b = body as { due_at?: string; due_days?: number };
    a.due_at = b.due_at ?? null; a.due_days = b.due_days ?? null;
    return { id: d[1], users_affected: affected({ course_code: a.code, target_kind: a.target_kind, role_key: a.role_key ?? undefined, user_id: a.user_id ?? undefined, required: a.required }).length };
  }
  if (method === "POST" && p === "/reminders") {
    const b = body as ReminderRequest;
    const all = reminderTargets(b);
    const fresh = all.filter((k) => !S.reminded.has(k));
    for (const k of fresh) S.reminded.add(k);
    const r = { sent: fresh.length, skipped: all.length - fresh.length };
    S.log.unshift({ id: `l-${S.log.length + 1}`, actor_user_id: "u-demo-9", actor_email: "admin@demo.test", action: "academy.reminder.send", entity_type: "academy", entity_id: null, method: "POST", path: "/api/v1/academy/admin/reminders", status_code: 200, ip: null, user_agent: null, before_json: null, after_json: { only: b.only, course: b.course_code ?? null, ...r }, created_at: new Date().toISOString() });
    return r;
  }
  const un = /^\/enrollments\/([^/]+)\/unlock$/.exec(p);
  if (method === "POST" && un) { S.locked.delete(decodeURIComponent(un[1])); return { id: un[1], unlocked: true }; }
  const rv = /^\/certificates\/([^/]+)\/revoke$/.exec(p);
  if (method === "POST" && rv) { S.revokedCerts.add(decodeURIComponent(rv[1])); return { id: rv[1], status: "revoked" }; }
  return NONE_ACADEMY;
}

/** Counts for the reminder preview, so the form can say how many people the choice reaches. */
export const _previewCount = (b: ReminderRequest): number => reminderTargets(b).filter((k) => !S.reminded.has(k)).length;
