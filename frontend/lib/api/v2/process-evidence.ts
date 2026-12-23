/**
 * Process evidence client (api/routes/process_evidence.py, prefix /api/v1; spec W3 section 13.1).
 *   POST /systems/{id}/process-evidence/runs            202 { run_id, job_id }; 409 lock held; 422 not an ABAP system
 *   GET  /systems/{id}/process-evidence/runs            { items: Run[] } newest first
 *   GET  /process-evidence/runs/{run_id}                Run
 *   GET  /systems/{id}/process-evidence/current         { run: Run | null, stale, age_days }
 *   GET  /process-evidence/runs/{run_id}/flow           { items: [{ from: {table, key}, to: {table, key}, type, date }] }
 * Every answer built on a run carries `evidence`: the run, the day SAP was read and the start of the document window.
 */
import { v2Get, v2Send } from "./client";

export type CoverageStatus = "ok" | "partial" | "not_read" | "not_in_dictionary" | "not_licensed";
export interface TableCoverage { status: CoverageStatus; rows: number | null; reason: string | null; from: string | null }
export type RunStatus = "queued" | "extracting" | "building" | "done" | "partial" | "failed";
export interface StageState { status: string; rows?: number | null; seconds?: number | null; error?: string | null }
export interface EvidenceRun {
  id: string; system_id: string; version_id: string | null; status: RunStatus;
  changedoc_from: string | null; doc_from: string | null; evidence_date: string | null; values_mode: "masked" | "off";
  coverage: Record<string, TableCoverage>; stages: Record<string, StageState>; manifest_sha256: string | null; error: string | null;
  requested_by_label: string | null; created_at: string; finished_at: string | null;
}
/** The reference every evidence answer carries. `from` is the start of the window: documents created before it were not read.
 *  Blast answers name it `doc_from` and add `stale`; exposure adds `purged`. */
export interface EvidenceRef { run_id: string; date: string | null; from?: string | null; doc_from?: string | null; stale?: boolean; purged?: boolean }
export interface CurrentEvidence { run: EvidenceRun | null; stale: boolean; age_days: number | null }
export interface FlowRef { table: string; key: string }
export interface FlowEdge { from: FlowRef; to: FlowRef; type: string; date: string | null }

const seg = (v: string) => encodeURIComponent(v);
export const OPEN_EVIDENCE: RunStatus[] = ["queued", "extracting", "building"];

export const getCurrentEvidence = (systemId: string): Promise<CurrentEvidence> => v2Get(`/systems/${seg(systemId)}/process-evidence/current`);
export const getEvidenceRuns = (systemId: string, limit = 10): Promise<{ items: EvidenceRun[] }> => v2Get(`/systems/${seg(systemId)}/process-evidence/runs`, { limit });
export const getEvidenceRun = (runId: string): Promise<EvidenceRun> => v2Get(`/process-evidence/runs/${seg(runId)}`);
export const startEvidenceRun = (systemId: string): Promise<{ run_id: string; job_id: string }> => v2Send("POST", `/systems/${seg(systemId)}/process-evidence/runs`);
export const getEvidenceFlow = (runId: string, docType: string, docKey: string): Promise<{ items: FlowEdge[] }> => v2Get(`/process-evidence/runs/${seg(runId)}/flow`, { doc_type: docType, doc_key: docKey });
