/**
 * Shadow load client (api/routes/shadow_load.py, prefix /api/v1; Wave 4 spec sections 5 and 9.1).
 * A shadow run predicts which records the target would refuse; a load log from the mock, or a reconciliation, is
 * compared with it. Nothing is sent to SAP. Message class and number appear only once learned from a real log.
 */
import { v2Get, v2Send } from "./client";

export type Basis = "live" | "baseline" | "learned";
export type Severity = "critical" | "high" | "medium" | "low" | "info";
/** `measured` when a reconciliation found the records; `inferred` when successes are the load file records the log holds no error for. */
export type SuccessBasis = "measured" | "inferred";

export interface NotEvaluated { predictor: string; reason: string; table: string | null }
export interface MatchCount { key: string; records: number; predicted: number }
export interface Match {
  id: string; stage: string | null; scope_records: number;
  tp: number; fp: number; fn: number; tn: number;
  match_rate: number | null; precision: number | null; recall: number | null;
  successes: SuccessBasis;
  by_predictor: { predictor: string; predicted: number; confirmed: number; precision: number | null }[];
  by_message: { msg_class: string; msg_no: string; text: string | null; records: number; predicted: number; top_predictor: string | null }[];
  unpredicted: { msg_class: string; msg_no: string; text: string | null; records: number; samples: string[] }[];
  /** Failing keys of the log that resolve to no record of the export. */
  unresolved_keys: number;
  held_back_predicted: number;
  /** Empty until the match has been learned from. */
  learned: Partial<{ message_maps: number; rules_added: number; rules_withdrawn: number }>;
  created_at: string;
}
export interface Shadow {
  run_id: string; config_basis: Basis | "mixed"; records: number; predicted_fail: number; predicted_provisional: number;
  not_evaluated: NotEvaluated[]; match: Match | null; created_at: string;
}
export interface ExpectedMessage { class: string; number: string; text: string | null; support: number }
export interface ShadowGroup {
  module: string; predictor: string; family: string; words: string; target_table: string; target_field: string; field_text: string | null;
  org_unit: string; severity: Severity; basis: Basis; provisional: boolean; records: number;
  expected_message: ExpectedMessage | null; measured_precision: number | null; open_documents?: number | null; samples: string[];
}
export interface ShadowRecord { record_key: string; source_table: string; target_table: string; target_field: string; org_unit: string; severity: Severity; basis: Basis }
export interface LoadLog {
  id: string; source: "upload" | "staging_load" | "reconciliation"; filename: string | null; status: "queued" | "parsed" | "compared" | "failed";
  stage: string | null; lines: number; records: number; failed_records: number; unresolved_keys: number;
  target_table: string | null; export_id: string | null; error_detail: string | null; created_by_label: string | null; created_at: string;
}
export interface LogColumnMap { key: string[]; msg_type?: string; msg_class?: string; msg_no?: string; msg_text?: string; target_table?: string; time?: string }
export interface LogPreview { headers: string[]; sample_rows: Record<string, string>[]; suggested_map: Partial<LogColumnMap>; remembered: boolean }
export interface LearnedRule {
  id: string; target_table: string; target_field: string; field_text: string | null; value: string | null; msg_class: string; msg_no: string; msg_text: string | null;
  support: number; contradicted: number; status: "active" | "withdrawn" | "dismissed"; updated_at: string;
}
export interface PredictorStat { id: string; family: string; words: string; severity: Severity; scope: string; predicted: number; confirmed: number; precision: number | null; provisional: boolean }

const run = (id: string) => `/migration/runs/${encodeURIComponent(id)}`;

export const getShadow = (runId: string): Promise<Shadow> => v2Get(`${run(runId)}/shadow`);
export const getShadowGroups = (runId: string, q: { module?: string; predictor?: string; org_unit?: string } = {}): Promise<{ items: ShadowGroup[] }> => v2Get(`${run(runId)}/shadow/groups`, q);
export const getShadowRecords = (runId: string, q: { predictor: string; target_field?: string; limit?: number; after?: string }): Promise<{ items: ShadowRecord[]; next: string | null }> => v2Get(`${run(runId)}/shadow/records`, q);
export const listLoadLogs = (runId: string): Promise<{ items: LoadLog[] }> => v2Get(`${run(runId)}/load-logs`);
export const getShadowMatches = (runId: string): Promise<{ items: Match[] }> => v2Get(`${run(runId)}/shadow/matches`);
export const compareShadow = (runId: string, exportId: string | null): Promise<{ job_id: string }> => v2Send("POST", `${run(runId)}/shadow/compare`, { export_id: exportId });
export const getShadowPredictors = (targetSystemId?: string): Promise<{ items: PredictorStat[] }> => v2Get("/migration/shadow/predictors", { target_system_id: targetSystemId });
export const getLearnedRules = (q: { target_system_id?: string; status?: string } = {}): Promise<{ items: LearnedRule[] }> => v2Get("/migration/shadow/learned", q);
export const dismissLearnedRule = (id: string, note?: string): Promise<LearnedRule> => v2Send("POST", `/migration/shadow/learned/${encodeURIComponent(id)}/dismiss`, { note });
export const deleteLoadLog = (id: string): Promise<void> => v2Send("DELETE", `/migration/load-logs/${encodeURIComponent(id)}`);

export function previewLoadLog(file: File): Promise<LogPreview> {
  const form = new FormData();
  form.append("file", file);
  return v2Send("POST", "/migration/load-logs/preview", form);
}
export function uploadLoadLog(runId: string, file: File, o: { column_map: LogColumnMap; export_id?: string; target_table?: string }): Promise<{ id: string; job_id: string | null }> {
  const form = new FormData();
  form.append("file", file);
  form.append("column_map", JSON.stringify(o.column_map));
  if (o.export_id) form.append("export_id", o.export_id);
  if (o.target_table) form.append("target_table", o.target_table);
  return v2Send("POST", `${run(runId)}/load-logs`, form);
}
