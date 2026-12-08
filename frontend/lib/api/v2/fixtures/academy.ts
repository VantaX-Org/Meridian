/** Academy fixture, shaped like api/routes/academy.py. In-memory and mutable so the learner flows run end to end under ?fixture=1. */
import type {
  Answers, AttemptPayload, AttemptResult, CertificateRef, CourseDetail, CourseModule, CourseStatus, ExamAttemptRow, MyAcademy, MyCertificate, MyCourse, Question, ReviewItem,
} from "../academy";

export const NONE_ACADEMY = Symbol("not an academy path");

const HOUR = 3_600_000;
const iso = (offsetMs: number): string => new Date(Date.now() + offsetMs).toISOString();

interface QDef { key: string; kind: Question["kind"]; prompt: string; options: { id: string; text: string }[]; answer: string[]; explanation: string }
/** Exported so tests and e2e can answer correctly. */
export const EXAM_BANK: QDef[] = [
  { key: "q1", kind: "single", prompt: "A supplier appears twice with different spellings. What do you do first?", answer: ["b"], explanation: "Compare the tax number before merging.",
    options: [{ id: "a", text: "Delete the newer record" }, { id: "b", text: "Compare the tax number and bank details" }, { id: "c", text: "Keep both and ignore it" }] },
  { key: "q2", kind: "multi", prompt: "Which of these are mandatory before a material is released?", answer: ["a", "c"], explanation: "Base unit and material group are required.",
    options: [{ id: "a", text: "Base unit of measure" }, { id: "b", text: "Marketing colour" }, { id: "c", text: "Material group" }, { id: "d", text: "Photo of the part" }] },
  { key: "q3", kind: "scenario", prompt: "A run shows a score of 78 and the gate is 85. A steward asks to sign off. What is right?", answer: ["a"], explanation: "Below the gate nothing is signed off.",
    options: [{ id: "a", text: "Decline and send the open findings back to the owners" }, { id: "b", text: "Sign off with a note" }, { id: "c", text: "Lower the gate for this run" }] },
  { key: "q4", kind: "order", prompt: "Put the clean cycle in order.", answer: ["a", "b", "c"], explanation: "Pull, clean, upload.",
    options: [{ id: "a", text: "Pull the data" }, { id: "b", text: "Clean it in Excel" }, { id: "c", text: "Upload and rescore" }] },
  { key: "q5", kind: "single", prompt: "Who owns a finding on a customer address?", answer: ["d"], explanation: "The data owner for the object owns it.",
    options: [{ id: "a", text: "Whoever opens it first" }, { id: "b", text: "The administrator" }, { id: "c", text: "Nobody" }, { id: "d", text: "The data owner for customers" }] },
];
const CHECK_BANK: QDef[] = [1, 2, 3].map((n) => ({
  key: `c${n}`, kind: "single" as const, prompt: ["What does a score show?", "Where do you start a clean cycle?", "What does a finding carry?"][n - 1], answer: ["a"], explanation: "",
  options: [[{ id: "a", text: "How ready the data is" }, { id: "b", text: "How big the file is" }], [{ id: "a", text: "On the object card" }, { id: "b", text: "In the audit log" }], [{ id: "a", text: "A rule, a record and an owner" }, { id: "b", text: "Only a number" }]][n - 1],
}));

interface ModDef { key: string; title: string; minutes: number; task: CourseModule["task"] & { match?: { path?: string } } }
interface CourseDef { code: string; title: string; summary: string; required: boolean; due_in_days: number | null; mods: ModDef[] }
const route = (instruction: string, target: string, path: string): ModDef["task"] => ({ kind: "route", instruction, target, practice: true, match: { path } });
const DEFS: CourseDef[] = [
  { code: "MER-101", title: "Getting started with Meridian", summary: "Find your way around and read a score.", required: true, due_in_days: null,
    mods: [{ key: "mer-101-01", title: "Your first score", minutes: 6, task: route("Open the Home screen.", "/", "^/$") }, { key: "mer-101-02", title: "Reading a finding", minutes: 8, task: route("Open the findings list.", "/work", "^/work") }] },
  { code: "MER-102", title: "Cleaning data", summary: "Run a clean cycle from pull to upload.", required: true, due_in_days: 10,
    mods: [{ key: "mer-102-01", title: "Pull and filter", minutes: 7, task: route("Open an object and filter by owner.", "/objects", "^/objects") },
      { key: "mer-102-02", title: "Clean and upload", minutes: 9, task: { kind: "attest", instruction: "Clean the practice workbook in Excel and upload it.", target: null, practice: false, statement: "I cleaned and uploaded the practice workbook." } }] },
  { code: "STW-201", title: "Stewardship essentials", summary: "Own findings and sign off objects.", required: true, due_in_days: 4,
    mods: [{ key: "stw-201-01", title: "Owning a finding", minutes: 8, task: route("Open the findings list.", "/work", "^/work") }] },
  { code: "STW-202", title: "Sign-off and gates", summary: "Apply the gates before you sign off.", required: true, due_in_days: 20,
    mods: [{ key: "stw-202-01", title: "Gates", minutes: 6, task: route("Open the findings list.", "/work", "^/work") }] },
];
const ELECTIVES = [{ code: "MIG-300", title: "Migration waves", mods: 2, minutes: 24 }, { code: "OBJ-310", title: "Object deep dive", mods: 3, minutes: 31 }];

interface ModState { watched: number; video: boolean; task: boolean; check: boolean; opened: boolean }
interface Cert extends MyCertificate { course: string }
interface Stored { kind: "check" | "exam"; course: string; module_key: string | null; questions: Question[]; answers: Answers; started_at: string; expires_at: string | null; no: number; result: AttemptResult | null }
interface World { mods: Record<string, ModState>; enrolled: Set<string>; certs: Cert[]; attempts: Record<string, Stored>; rows: Record<string, ExamAttemptRow[]>; retry: Record<string, string>; seq: number }
let world: World | null = null;

const blank = (): ModState => ({ watched: 0, video: false, task: false, check: false, opened: false });
const done = (): ModState => ({ watched: 400, video: true, task: true, check: true, opened: true });

function seed(): World {
  const w: World = { mods: {}, enrolled: new Set(["MER-101", "MER-102", "STW-201", "STW-202"]), certs: [], attempts: {}, rows: {}, retry: {}, seq: 0 };
  for (const d of DEFS) for (const m of d.mods) w.mods[m.key] = blank();
  for (const k of ["mer-101-01", "mer-101-02", "mer-102-01", "stw-201-01", "stw-202-01"]) w.mods[k] = done();
  w.certs.push({ id: "cert-mer-101", kind: "course", title: "Getting started with Meridian", code: "MER-101", serial: "MER-2026-000101", score_pct: 100, issued_at: iso(-20 * 24 * HOUR), expires_at: iso(345 * 24 * HOUR), status: "valid", course: "MER-101" });
  w.rows["MER-101"] = [{ id: "att-101", attempt_no: 1, status: "submitted", score_pct: 100, passed: true, started_at: iso(-20 * 24 * HOUR), submitted_at: iso(-20 * 24 * HOUR + 600_000) }];
  w.rows["STW-201"] = [{ id: "att-201", attempt_no: 1, status: "submitted", score_pct: 60, passed: false, started_at: iso(-HOUR / 2), submitted_at: iso(-HOUR / 3) }];
  w.retry["STW-201"] = iso(HOUR);
  w.attempts["att-201"] = { kind: "exam", course: "STW-201", module_key: null, questions: [], answers: {}, started_at: iso(-HOUR / 2), expires_at: null, no: 1,
    result: { attempt_id: "att-201", status: "submitted", passed: false, score_pct: 60, correct: 3, total: 5, pass_mark: 80, duration_s: 600, module_scores: [{ module_key: "stw-201-01", title: "Owning a finding", correct: 3, total: 5 }],
      review: [{ key: "q3", prompt: EXAM_BANK[2].prompt, your_answer: ["b"], correct: false }, { key: "q5", prompt: EXAM_BANK[4].prompt, your_answer: ["a"], correct: false }], retry_at: iso(HOUR), certificate: null, path_certificate: null } };
  return w;
}
const W = (): World => (world ??= seed());
export const resetAcademyFixture = (): void => { world = null; };

function fail(status: number, code: string, extra: Record<string, unknown> = {}): never {
  const detail = { code, ...extra };
  throw Object.assign(new Error(code), { status, response: { status, data: { detail } } });
}

const def = (code: string): CourseDef => DEFS.find((d) => d.code === code) ?? fail(404, "course_not_found");
const moduleDone = (k: string): boolean => { const s = W().mods[k]; return s.video && s.task && s.check; };
const locked = (d: CourseDef, i: number): boolean => i > 0 && !moduleDone(d.mods[i - 1].key);
const allDone = (d: CourseDef): boolean => d.mods.every((m) => moduleDone(m.key));
const certOf = (code: string): Cert | undefined => W().certs.find((c) => c.course === code && c.kind === "course");
const refOf = (c: Cert | undefined): CertificateRef | null => (c ? { id: c.id, serial: c.serial, expires_at: c.expires_at } : null);
const retryOf = (code: string): string | null => { const r = W().retry[code]; return r && Date.parse(r) > Date.now() ? r : null; };

function statusOf(d: CourseDef): CourseStatus {
  if (certOf(d.code)) return "passed";
  const rows = W().rows[d.code] ?? [];
  if (rows.some((r) => r.passed === false) && retryOf(d.code)) return "failed";
  return d.mods.some((m) => W().mods[m.key].video || W().mods[m.key].opened) ? "in_progress" : "not_started";
}

function myCourse(d: CourseDef): MyCourse {
  const rows = W().rows[d.code] ?? [];
  const next = d.mods.find((m) => !moduleDone(m.key));
  const scores = rows.map((r) => r.score_pct ?? 0);
  return { code: d.code, title: d.title, kind: "course", version: 1, required: d.required, source: d.required ? "role" : "elective", status: statusOf(d), overdue: false,
    due_at: d.due_in_days == null ? null : iso(d.due_in_days * 24 * HOUR), modules_total: d.mods.length, modules_done: d.mods.filter((m) => moduleDone(m.key)).length,
    minutes_left: d.mods.filter((m) => !moduleDone(m.key)).reduce((n, m) => n + m.minutes, 0), next: next ? { module_key: next.key, title: next.title } : null,
    exam: { unlocked: allDone(d), attempts: rows.length, best_score_pct: scores.length ? Math.max(...scores) : null, retry_at: retryOf(d.code) }, certificate: refOf(certOf(d.code)) };
}

function me(): MyAcademy {
  const courses = DEFS.filter((d) => W().enrolled.has(d.code)).map(myCourse);
  const req = courses.filter((c) => c.required);
  return { role: "steward", path: { role: "steward", label: "Steward", required_total: req.length, required_passed: req.filter((c) => c.status === "passed").length, certificate_id: null },
    courses, electives: ELECTIVES.filter((e) => !W().enrolled.has(e.code)).map((e) => ({ code: e.code, title: e.title, modules_total: e.mods, minutes: e.minutes })),
    certificates: W().certs.map((c) => { const { course, ...rest } = c; void course; return rest; }) };
}

function course(code: string): CourseDetail {
  const d = def(code);
  if (!W().enrolled.has(d.code)) fail(404, "not_enrolled");
  const modules: CourseModule[] = d.mods.map((m, i) => {
    const s = W().mods[m.key];
    return { key: m.key, position: i + 1, title: m.title, objectives: ["Know what the screen shows", "Do the task once on practice data"], duration_s: m.minutes * 60, video: null,
      transcript_md: `## ${m.title}\n\nThis lesson walks through ${m.title.toLowerCase()} on practice data.\n\n- Open the screen\n- Follow the steps\n- Check your result`,
      chapters: [{ t: 0, label: "Overview" }, { t: 120, label: "Steps" }],
      task: { kind: m.task.kind, instruction: m.task.instruction, target: m.task.target, practice: m.task.practice, statement: m.task.statement ?? null },
      progress: { video_watched_s: s.watched, video_done: s.video, task_done: s.task, check_passed: s.check, completed: moduleDone(m.key), locked: locked(d, i) } };
  });
  return { code: d.code, title: d.title, summary: d.summary, version: 1, pass_mark: 80, questions_per_attempt: EXAM_BANK.length, time_limit_min: EXAM_BANK.length * 2, status: statusOf(d), modules,
    exam: { unlocked: allDone(d), attempts: [...(W().rows[d.code] ?? [])], retry_at: retryOf(d.code) } };
}

const owner = (key: string): { d: CourseDef; m: ModDef; i: number } => {
  for (const d of DEFS) { const i = d.mods.findIndex((m) => m.key === key); if (i >= 0) return { d, m: d.mods[i], i }; }
  return fail(404, "module_not_found");
};

/** Options are shown in a different order than the answer key, as the API shuffles per attempt. */
const publicQ = (q: QDef, module_key: string | null): Question => {
  const opts = q.kind === "order" ? [...q.options].reverse() : q.options;
  return { key: q.key, kind: q.kind, module_key, prompt: q.prompt, options: opts.map(({ id, text }) => ({ id, text })) };
};
const asList = (v: unknown): string[] => (typeof v === "string" ? [v] : Array.isArray(v) ? (v as string[]) : []);
const correct = (q: QDef, given: unknown): boolean => {
  const got = asList(given);
  return q.kind === "order" ? got.join() === q.answer.join() : got.length === new Set(got).size && got.length === q.answer.length && q.answer.every((a) => got.includes(a));
};

function begin(kind: "check" | "exam", courseCode: string, module_key: string | null, bank: QDef[], minutes: number | null): AttemptPayload {
  const w = W();
  const id = `att-fx-${++w.seq}`;
  const no = kind === "exam" ? (w.rows[courseCode]?.length ?? 0) + 1 : w.seq;
  const questions = bank.map((q) => publicQ(q, module_key ?? (q.key.startsWith("c") ? null : def(courseCode).mods[0].key)));
  const st: Stored = { kind, course: courseCode, module_key, questions, answers: {}, started_at: new Date().toISOString(), expires_at: minutes ? iso(minutes * 60_000) : null, no, result: null };
  w.attempts[id] = st;
  if (kind === "exam") (w.rows[courseCode] ??= []).push({ id, attempt_no: no, status: "open", score_pct: null, passed: null, started_at: st.started_at, submitted_at: null });
  return payload(id, st);
}
const payload = (id: string, s: Stored): AttemptPayload => ({ attempt_id: id, kind: s.kind, attempt_no: s.no, started_at: s.started_at, expires_at: s.expires_at, pass_mark: s.kind === "check" ? 100 : 80, answers: s.answers, questions: s.questions });

function grade(id: string, s: Stored, answers: Answers, expired: boolean): AttemptResult {
  const w = W();
  const bank = s.kind === "check" ? CHECK_BANK : EXAM_BANK;
  const verdict = bank.map((q) => ({ q, ok: correct(q, answers[q.key]) }));
  const n = verdict.filter((v) => v.ok).length;
  const pct = Math.round((n / bank.length) * 100);
  const passed = s.kind === "check" ? n === bank.length : pct >= 80;
  const review: ReviewItem[] = verdict.filter((v) => passed || !v.ok).map(({ q, ok }) => (passed
    ? { key: q.key, prompt: q.prompt, your_answer: asList(answers[q.key]), correct: ok, correct_answer: q.answer, explanation: q.explanation }
    : { key: q.key, prompt: q.prompt, your_answer: asList(answers[q.key]), correct: false }));
  const d = s.module_key ? owner(s.module_key).d : def(s.course);
  const res: AttemptResult = { attempt_id: id, status: expired ? "expired" : "submitted", passed, score_pct: pct, correct: n, total: bank.length, pass_mark: s.kind === "check" ? 100 : 80, duration_s: 420,
    module_scores: d.mods.map((m, i) => ({ module_key: m.key, title: m.title, correct: i === 0 ? n : bank.length, total: bank.length })), review, retry_at: null, certificate: null, path_certificate: null };
  if (s.kind === "check" && s.module_key) { if (passed) w.mods[s.module_key].check = true; }
  if (s.kind === "exam") {
    const row = w.rows[s.course].find((r) => r.id === id);
    if (row) Object.assign(row, { status: expired ? "expired" : "submitted", score_pct: pct, passed, submitted_at: new Date().toISOString() });
    if (passed) {
      const c: Cert = { id: `cert-${s.course.toLowerCase()}`, kind: "course", title: d.title, code: s.course, serial: `MER-2026-${String(900 + w.seq).padStart(6, "0")}`, score_pct: pct, issued_at: new Date().toISOString(), expires_at: iso(365 * 24 * HOUR), status: "valid", course: s.course };
      w.certs = w.certs.filter((x) => x.id !== c.id).concat(c);
      res.certificate = refOf(c);
      const reqs = DEFS.filter((x) => x.required);
      if (reqs.every((x) => certOf(x.code))) res.path_certificate = { id: "cert-path", serial: "MER-2026-PATH001", expires_at: iso(365 * 24 * HOUR) };
    } else {
      const fails = w.rows[s.course].filter((r) => r.passed === false).length;
      w.retry[s.course] = res.retry_at = iso(fails >= 3 ? 24 * HOUR : HOUR);
    }
  }
  s.result = res;
  return res;
}

export function academyRead(path: string): unknown {
  if (!path.startsWith("/academy")) return NONE_ACADEMY;
  if (path === "/academy/me") return me();
  let m = /^\/academy\/courses\/([^/]+)$/.exec(path);
  if (m) return course(m[1]);
  m = /^\/academy\/attempts\/([^/]+)$/.exec(path);
  if (m) {
    const s = W().attempts[m[1]] ?? fail(404, "attempt_not_found");
    return s.result ?? payload(m[1], s);
  }
  m = /^\/academy\/verify\/([^/]+)$/.exec(path);
  if (m) {
    const c = W().certs.find((x) => x.serial === decodeURIComponent(m[1]).toUpperCase()) ?? fail(404, "certificate_not_found");
    return { valid: c.status === "valid", status: c.status, serial: c.serial, learner: "Demo Learner", title: c.title, code: c.code, version: 1, score_pct: c.score_pct, issued_at: c.issued_at, expires_at: c.expires_at, tenant: "Demo Company" };
  }
  return NONE_ACADEMY;
}

export function academyWrite(method: string, path: string, body: unknown): unknown {
  if (!path.startsWith("/academy")) return NONE_ACADEMY;
  const w = W();
  const b = (body ?? {}) as Record<string, unknown>;
  let m = /^\/academy\/courses\/([^/]+)\/enrol$/.exec(path);
  if (m) {
    const code = m[1].toUpperCase();
    const created = !w.enrolled.has(code);
    if (created && ELECTIVES.some((e) => e.code === code)) w.enrolled.add(code);
    return { code, enrolled: true, created };
  }
  m = /^\/academy\/courses\/([^/]+)\/exam\/attempts$/.exec(path);
  if (m) {
    const code = m[1].toUpperCase();
    const d = def(code);
    if (!w.enrolled.has(code)) fail(404, "not_enrolled");
    const open = (w.rows[code] ?? []).find((r) => r.status === "open");
    if (open) { const st = w.attempts[open.id]; if (st) return payload(open.id, st); }
    if (!allDone(d)) fail(409, "modules_incomplete");
    const r = retryOf(code);
    if (r) fail(409, "cooldown", { retry_at: r });
    return begin("exam", code, null, EXAM_BANK, EXAM_BANK.length * 2);
  }
  m = /^\/academy\/modules\/([^/]+)\/(video|transcript-read|task\/open|task\/check|check\/attempts)$/.exec(path);
  if (m) {
    const { d, m: md, i } = owner(m[1]);
    const s = w.mods[m[1]];
    if (locked(d, i)) fail(409, "module_locked");
    s.opened = true;
    switch (m[2]) {
      case "video": s.watched = Math.max(s.watched, Number(b.watched_s) || 0); if (b.ended || s.watched >= md.minutes * 54) s.video = true; return { video_watched_s: s.watched, video_done: s.video };
      case "transcript-read": s.video = true; return { video_done: true };
      case "task/open": return { kind: md.task.kind, instruction: md.task.instruction, target: md.task.target, practice: md.task.practice };
      case "task/check": {
        const ev = (b.evidence ?? {}) as { path?: string; attested?: boolean };
        if (md.task.kind === "attest") { if (!ev.attested) return { done: false, reason: "not_attested" }; }
        else if (md.task.kind === "route") { if (!new RegExp(md.task.match?.path ?? "$^").test(ev.path ?? "")) return { done: false, reason: "path_mismatch" }; }
        s.task = true;
        return { done: true };
      }
      default:
        if (!s.video) fail(409, "video_not_done");
        return begin("check", d.code, m[1], CHECK_BANK, null);
    }
  }
  m = /^\/academy\/attempts\/([^/]+)(\/submit)?$/.exec(path);
  if (m) {
    const s = w.attempts[m[1]] ?? fail(404, "attempt_not_found");
    if (s.result) fail(409, "attempt_not_open");
    const answers = (b.answers ?? {}) as Answers;
    if (method === "PATCH") { s.answers = { ...s.answers, ...answers }; return { saved: true }; }
    return grade(m[1], s, { ...s.answers, ...answers }, !!s.expires_at && Date.parse(s.expires_at) < Date.now());
  }
  return NONE_ACADEMY;
}
