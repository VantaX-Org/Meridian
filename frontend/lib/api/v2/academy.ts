/**
 * Academy learner API (api/routes/academy.py). Course codes are upper case on the wire (STW-201) and lower case in URLs.
 * Failures carry `response.data.detail` as an object `{ code, ... }`; `academyError` reads it.
 */
import { v2Get, v2Send } from "./client";

export type CourseStatus = "not_started" | "in_progress" | "passed" | "failed" | "expired";
export type QuestionKind = "single" | "multi" | "scenario" | "order";
export type TaskKind = "route" | "audit" | "attest";

export interface CertificateRef { id: string; serial: string; expires_at: string | null }
export interface MyCourse {
  code: string; title: string; kind: string; version: number; required: boolean; source: string; status: CourseStatus;
  overdue: boolean; due_at: string | null; modules_total: number; modules_done: number; minutes_left: number;
  next: { module_key: string; title: string } | null;
  exam: { unlocked: boolean; attempts: number; best_score_pct: number | null; retry_at: string | null };
  certificate: CertificateRef | null;
}
export interface Elective { code: string; title: string; modules_total: number; minutes: number }
export interface MyCertificate {
  id: string; kind: string; title: string; code: string | null; serial: string; score_pct: number | null;
  issued_at: string; expires_at: string | null; status: "valid" | "superseded" | "expired" | "revoked";
}
export interface MyAcademy {
  role: string;
  path: { role: string; label: string; required_total: number; required_passed: number; certificate_id: string | null };
  courses: MyCourse[]; electives: Elective[]; certificates: MyCertificate[];
}

export interface TaskMatch { path?: string; query?: Record<string, string>; action?: string }
export interface ModuleTask { kind: TaskKind | null; instruction: string | null; target: string | null; practice: boolean | null; statement?: string | null; match?: TaskMatch | null }
export interface ModuleProgress { video_watched_s: number; video_done: boolean; task_done: boolean; check_passed: boolean; completed: boolean; locked: boolean }
export interface CourseModule {
  key: string; position: number; title: string; objectives: string[]; duration_s: number;
  video: { mp4: string | null; poster: string | null; captions: string | null } | null;
  transcript_md: string; chapters: { t: number; label: string }[]; task: ModuleTask; progress: ModuleProgress;
}
export interface ExamAttemptRow { id: string; attempt_no: number; status: "open" | "submitted" | "expired"; score_pct: number | null; passed: boolean | null; started_at: string; submitted_at: string | null }
export interface CourseDetail {
  code: string; title: string; summary: string; version: number; pass_mark: number; questions_per_attempt: number; time_limit_min: number;
  status: CourseStatus; modules: CourseModule[];
  exam: { unlocked: boolean; attempts: ExamAttemptRow[]; retry_at: string | null };
}

export interface Question { key: string; kind: QuestionKind; module_key: string | null; prompt: string; options: { id: string; text: string }[] }
/** Answers by question key: the chosen option id, a list of ids (multi, order), or nothing yet. */
export type Answers = Record<string, string | string[]>;
export interface AttemptPayload {
  attempt_id: string; kind: "check" | "exam" | "task"; attempt_no: number; started_at: string; expires_at: string | null;
  pass_mark: number; answers: Answers; questions: Question[];
}
export interface ReviewItem { key: string; prompt: string; your_answer: string | string[] | null; correct: boolean; correct_answer?: string | string[]; explanation?: string }
export interface AttemptResult {
  attempt_id: string; status: "submitted" | "expired"; passed: boolean; score_pct: number; correct: number; total: number; pass_mark: number;
  duration_s: number; module_scores: { module_key: string; title: string; correct: number; total: number }[];
  review: ReviewItem[]; retry_at: string | null; certificate: CertificateRef | null; path_certificate: CertificateRef | null;
  kind?: "check" | "exam"; course_code?: string;
}
export const isResult = (a: AttemptPayload | AttemptResult): a is AttemptResult => "status" in a && (a.status === "submitted" || a.status === "expired");

export interface TaskCheck { done: boolean; reason?: string }
export interface TaskEvidence { path?: string; query?: Record<string, string>; attested?: boolean; at?: string }

export const courseUrl = (code: string): string => code.toLowerCase();

export const getMyAcademy = (): Promise<MyAcademy> => v2Get("/academy/me");
export const getCourse = (code: string): Promise<CourseDetail> => v2Get(`/academy/courses/${code.toUpperCase()}`);
export const enrol = (code: string): Promise<{ code: string; enrolled: boolean; created: boolean }> => v2Send("POST", `/academy/courses/${code.toUpperCase()}/enrol`);
export const postVideo = (key: string, watched_s: number, ended: boolean): Promise<{ video_watched_s: number; video_done: boolean }> => v2Send("POST", `/academy/modules/${key}/video`, { watched_s, ended });
export const postTranscriptRead = (key: string): Promise<{ video_done: boolean }> => v2Send("POST", `/academy/modules/${key}/transcript-read`);
export const openTask = (key: string): Promise<ModuleTask> => v2Send("POST", `/academy/modules/${key}/task/open`);
export const checkTask = (key: string, evidence: TaskEvidence): Promise<TaskCheck> => v2Send("POST", `/academy/modules/${key}/task/check`, { evidence });
export const startCheck = (key: string): Promise<AttemptPayload> => v2Send("POST", `/academy/modules/${key}/check/attempts`);
export const startExam = (code: string): Promise<AttemptPayload> => v2Send("POST", `/academy/courses/${code.toUpperCase()}/exam/attempts`);
export const getAttempt = (id: string): Promise<AttemptPayload | AttemptResult> => v2Get(`/academy/attempts/${id}`);
export const saveAnswers = (id: string, answers: Answers): Promise<{ saved: boolean }> => v2Send("PATCH", `/academy/attempts/${id}`, { answers });
export const submitAttempt = (id: string, answers: Answers): Promise<AttemptResult> => v2Send("POST", `/academy/attempts/${id}/submit`, { answers });
export const certificatePdfUrl = (id: string): string => `/api/v1/academy/certificates/${id}/pdf`;
/** What anyone signed in may see of a certificate: no email, role or attempts. */
export interface CertificateVerification {
  valid: boolean; status: "valid" | "superseded" | "expired" | "revoked"; serial: string; learner: string; title: string; code: string | null;
  version: number | null; score_pct: number | null; issued_at: string; expires_at: string | null; tenant: string;
}
export const verifyCertificate = (serial: string): Promise<CertificateVerification> => v2Get(`/academy/verify/${encodeURIComponent(serial)}`);

export interface AcademyError { code: string; retry_at?: string }
/** The `{ code, retry_at }` an Academy failure carries, or null when the failure is something else. */
export function academyError(err: unknown): AcademyError | null {
  const d = (err as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail;
  if (d && typeof d === "object" && typeof (d as { code?: unknown }).code === "string") return d as AcademyError;
  return null;
}
