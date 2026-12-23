/**
 * Record-level contracts (api/routes/contract_breaches.py; Wave 5 spec sections 7 and 9.4).
 *   GET /contracts/{id}/records?status&clause&limit&after   GET .../records/summary   GET .../records/runs?limit
 *   POST .../records/resolve { ids, action, note }   POST .../records/backfill { version_id }
 *   POST /contracts/records/validate { record_contract, system_id }
 */
import { v2Get, v2Send } from "./client";

export type ViolationStatus = "open" | "waived" | "resolved";
export interface RecordViolation {
  id: string; clause_id: string; clause_reading: string; table_name: string; record_key: string; op: "insert" | "update" | "delete" | string; field: string | null;
  field_values: Record<string, string | null>; changed_by: string | null; changed_tcode: string | null; changed_at: string | null;
  status: ViolationStatus; first_version: string | null; last_version: string | null;
  /** Date of the first extraction that saw the violation. Optional: not in the section 9.4 list. */
  first_seen_at?: string | null;
}
export interface ContractRecordRun { id: string; version_id: string; finished_at: string | null; checked: number; violations: number; new: number; resolved: number; not_compared: string[] }
export interface RecordSummary { open: number; by_clause: { clause_id: string; reading?: string; open: number }[]; last_run: ContractRecordRun | null; not_compared: string[]; new_last_run?: number; resolved?: number }
export interface RecordPage { items: RecordViolation[]; next: string | null; total: number }
export interface ValidateResult { errors: string[]; clauses: { id: string; rule_id: string | null; check_class: string; reading: string }[] }

const seg = (v: string) => encodeURIComponent(v);
export const getRecordSummary = (id: string): Promise<RecordSummary> => v2Get(`/contracts/${seg(id)}/records/summary`);
export const listRecordViolations = (id: string, q: { status?: string; clause?: string; limit?: number; after?: string } = {}): Promise<RecordPage> => v2Get(`/contracts/${seg(id)}/records`, q);
export const listRecordRuns = (id: string, limit = 10): Promise<{ items: ContractRecordRun[] }> => v2Get(`/contracts/${seg(id)}/records/runs`, { limit });
export const resolveRecords = (id: string, ids: string[], action: "waive" | "reopen", note: string): Promise<{ updated: number }> => v2Send("POST", `/contracts/${seg(id)}/records/resolve`, { ids, action, note });
export const validateRecordContract = (record_contract: unknown, system_id: string): Promise<ValidateResult> => v2Send("POST", "/contracts/records/validate", { record_contract, system_id });
