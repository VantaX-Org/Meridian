/**
 * Blast radius and the second approver (api/routes/blast.py; spec W3 section 13.3).
 *   GET  /blast/records/{module}/{record_key:path}?system_id=
 *   GET  /blast/documents?system_id&object&object_id&kind&org_key&limit&after     410 when the snapshot was purged
 *   POST /blast/assess { subject_kind, subject_id }      Assessment, or 202 { job_id } above 2,000 records
 *   GET  /blast/assessments/{subject_kind}/{subject_id}  latest Assessment, 404 when none
 *   GET  /merge-requests?status=   POST /merge-requests/{id}/approve { note }   POST /merge-requests/{id}/reject { reason }
 * Amounts are stored document values per currency. They are never converted or added across currencies or kinds.
 */
import { v2Get, v2Send } from "./client";
import type { CoverageStatus, EvidenceRef } from "./process-evidence";

export type BlastLevel = "none" | "info" | "second_approver" | "unknown";
export type BlastGate = "off" | "warn" | "enforce";
export type SubjectKind = "fix_batch" | "merge" | "writeback_request" | "golden_writeback" | "dormant" | "record";
export type ByCurrency = Record<string, number> | null;
export interface BlastKind {
  kind: string; label: string; status: CoverageStatus | "stale"; records?: number; documents: number | null; by_currency: ByCurrency;
  oldest_date?: string | null; next_due_date?: string | null; flags?: Record<string, number>;
}
export interface RecordBlast { evidence: EvidenceRef | null; level: BlastLevel; kinds: BlastKind[]; not_checked: string[] }
/** One row per document and currency (items: how many item lines it has). `cursor` is the `after` of the next page. */
export interface BlastDocument { doc_key: string; currency: string | null; items: number; date: string | null; due_date: string | null; amount: number | null; follow_on: number | null; cursor: string }
export interface BlastDocumentList { evidence: EvidenceRef | null; items: BlastDocument[]; next: string | null }
export interface BlastRisk { code: string; level: BlastLevel; records: number; documents: number; by_currency: ByCurrency; by_kind?: Record<string, unknown>; sample: string[] }
/** `kinds` arrives as a list or, as stored, a map from kind id to its figures; `kindsOf` reads both. */
export interface Assessment {
  id: string; system_id?: string | null; subject_kind: SubjectKind; subject_id: string; level: BlastLevel; gate: BlastGate; second_approver_required: boolean; records: number;
  kinds: BlastKind[] | Record<string, Omit<BlastKind, "kind" | "label"> & { label?: string }>; risks: BlastRisk[]; evidence: EvidenceRef | null; computed_at: string;
  /** Not sent by the API today: the screen falls back to a plain sentence. */
  reason?: string | null;
}
export type AssessResult = Assessment | { job_id: string };
export interface MergeRequest {
  id: string; match_score_id: string; domain: string; survivor_key: string; merged_key: string; reason: string | null;
  status: "pending" | "approved" | "rejected" | "expired" | "merged" | "failed"; requested_by_label: string | null; decided_by_label: string | null;
  decision_note: string | null; created_at: string; decided_at: string | null; expires_at: string | null; assessment: Assessment | null;
}

const seg = (v: string) => encodeURIComponent(v);
export const isJob = (r: AssessResult): r is { job_id: string } => "job_id" in r;
export const kindsOf = (a: Pick<Assessment, "kinds">): BlastKind[] =>
  Array.isArray(a.kinds) ? a.kinds : Object.entries(a.kinds ?? {}).map(([kind, v]) => ({ kind, label: v.label ?? kind, ...v }) as BlastKind);

export const getRecordBlast = (systemId: string, module: string, recordKey: string): Promise<RecordBlast> => v2Get(`/blast/records/${seg(module)}/${recordKey.split("/").map(seg).join("/")}`, { system_id: systemId });
export const getBlastDocuments = (q: { system_id: string; object: string; object_id: string; kind: string; org_key?: string; limit?: number; after?: string }): Promise<BlastDocumentList> => v2Get("/blast/documents", { ...q });
export const assessBlast = (subject_kind: SubjectKind, subject_id: string): Promise<AssessResult> => v2Send("POST", "/blast/assess", { subject_kind, subject_id });
export const getAssessment = (kind: SubjectKind, id: string): Promise<Assessment> => v2Get(`/blast/assessments/${seg(kind)}/${seg(id)}`);
/** The latest assessment, computed when none exists yet. */
export async function loadAssessment(kind: SubjectKind, id: string): Promise<AssessResult> {
  try { return await getAssessment(kind, id); } catch (e) {
    if ((e as { response?: { status?: number } })?.response?.status === 404) return assessBlast(kind, id);
    throw e;
  }
}
export const getMergeRequests = (status = "pending"): Promise<{ items: MergeRequest[] }> => v2Get("/merge-requests", { status });
export const approveMergeRequest = (id: string, note: string): Promise<{ status: string; event_id: string | null }> => v2Send("POST", `/merge-requests/${seg(id)}/approve`, { note });
export const rejectMergeRequest = (id: string, reason: string): Promise<{ status: string }> => v2Send("POST", `/merge-requests/${seg(id)}/reject`, { reason });
