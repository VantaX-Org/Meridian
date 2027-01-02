/**
 * Aletheia verified fixes client (api/routes/aletheia_fix_drafts.py). Reads need `view`, every write needs `manage_rules`.
 *
 *   GET  /aletheia/fix-drafts/coverage            rules per object and how many carry an auto_fix
 *   GET  /aletheia/fix-drafts                     stored drafts (pending, approved, rejected)
 *   POST /aletheia/fix-drafts                     draft and verify a fix for one rule; stored pending, never applied
 *   POST /aletheia/fix-drafts/{rule}/approve      a steward approves; the steps then act as the rule's auto_fix
 *   POST /aletheia/fix-drafts/{rule}/reject       a steward rejects
 *   POST /aletheia/fix-drafts/approve-many        approve up to 500 drafts, each decided on its own
 *   POST /aletheia/fix-drafts/bulk                draft a fix for every failing rule and move check (background)
 *   GET  /aletheia/fix-drafts/bulk                the last bulk run, per object
 *
 * Fixes are derived from the rule's type and source first (value list, check table, target keys, DATS date), then
 * reshaped by the engine's own operations, and only then drafted by the model, which sees only the aggregated shape
 * of the failing values (masks, lengths, case), never a value. The person who drafted a fix cannot approve it.
 */
import { v2Get, v2Send } from "./client";

export interface FixShape {
  total_failing: number;
  blank: number;
  masks: { mask: string; count: number }[];
  other_masks: number;
  lengths: { length: number; count: number }[];
  case: Record<string, number>;
  leading_ws: number;
  trailing_ws: number;
  inner_ws: number;
  legend: Record<string, string>;
}

export interface FixVerification {
  failing: number;
  fixed: number;
  rejected: number;
  still_failing: number;
  touched_passing: number;
  broken: number;
}

export type FixStatus = "pending" | "approved" | "rejected" | "none";

export interface FixDraft {
  rule_id: string;
  module?: string | null;
  field?: string | null;
  rule_text?: string | null;
  field_text?: string | null;
  status: FixStatus;
  source?: "derived" | "deterministic" | "llm" | "registry" | null;
  /** How the fix was found (fix_derive kind), or "instruction" for a move check whose fix is the registry's text. */
  kind?: string | null;
  /** Where its value comes from: the rule's list, the DDIC domain, a check table, the target's keys. */
  basis?: { kind: string; object?: string | null; target?: string | null } | null;
  instruction?: string | null;
  message_id?: string | null;
  /** Why there is no draft (status none). */
  reason?: string | null;
  drafted_by?: string | null;
  version_id?: string | null;
  steps: Record<string, unknown>[];
  confidence?: string | null;
  shape?: FixShape | null;
  verification?: FixVerification | null;
  errors: string[];
  llm_tried: boolean;
  drafted_at?: string | null;
  decided_at?: string | null;
  decided_by?: string | null;
  note?: string | null;
}

export interface FixCoverage {
  module: string;
  rules: number;
  /** Carries a fix today: its own, or one the engine derives as the rule runs. */
  with_fix: number;
  /** Its own auto_fix or fix value. */
  explicit?: number;
  /** Derived by the engine as the rule runs (value list, domain, check table, pattern, copy). */
  implicit?: number;
  /** Derived from the rule's source; executable once a verified draft is approved. */
  derived?: number;
  executable?: number;
  by_kind?: Record<string, number>;
  /** Why the rest has none, by reason code. */
  no_fix?: Record<string, number>;
}

export interface FixBulkModule { module: string; version_id?: string | null; failing: number; drafted: number; instructions: number; decided: number; none: Record<string, number> }
export interface FixBulkRun { status: "none" | "queued" | "done" | "timed_out" | string; started_at?: string | null; finished_at?: string | null; requested_by?: string | null; use_llm: boolean; modules: FixBulkModule[] }
export interface FixBulkDecision { rule_id: string; status?: string | null; error?: string | null }

export const getFixCoverage = (): Promise<{ modules: FixCoverage[] }> => v2Get("/aletheia/fix-drafts/coverage");
export const getFixDrafts = (): Promise<{ drafts: FixDraft[] }> => v2Get("/aletheia/fix-drafts");
export const draftFix = (module: string, ruleId: string, useLlm = true): Promise<FixDraft> =>
  v2Send("POST", "/aletheia/fix-drafts", { module, rule_id: ruleId, use_llm: useLlm });
export const approveFix = (ruleId: string, note?: string): Promise<FixDraft> => v2Send("POST", `/aletheia/fix-drafts/${encodeURIComponent(ruleId)}/approve`, { note });
export const rejectFix = (ruleId: string, note?: string): Promise<FixDraft> => v2Send("POST", `/aletheia/fix-drafts/${encodeURIComponent(ruleId)}/reject`, { note });
export const approveFixes = (ruleIds: string[], note?: string): Promise<{ results: FixBulkDecision[] }> =>
  v2Send("POST", "/aletheia/fix-drafts/approve-many", { rule_ids: ruleIds, note });
export const startFixBulk = (modules?: string[], useLlm = false): Promise<{ status: string; task_id?: string | null }> =>
  v2Send("POST", "/aletheia/fix-drafts/bulk", { modules: modules ?? null, use_llm: useLlm });
export const getFixBulk = (): Promise<FixBulkRun> => v2Get("/aletheia/fix-drafts/bulk");

/** GET /fix-quality (api/routes/fix_quality.py): per-issue fix coverage, steward acceptance and band calibration. */
export interface FixBand { band: string; promised: number; decided: number; kept: number; share?: number | null; low?: number | null; high?: number | null }
export interface FixRuleQuality { check_id: string; open: number; with_fix: number; coverage?: number | null; decided: number; kept: number; acceptance?: number | null }
export interface FixObjectQuality extends FixRuleQuality { module: string; bands: FixBand[]; rules: FixRuleQuality[] }
export interface FixQuality { min_n: number; modules: FixObjectQuality[] }
export const getFixQuality = (): Promise<FixQuality> => v2Get("/fix-quality");
