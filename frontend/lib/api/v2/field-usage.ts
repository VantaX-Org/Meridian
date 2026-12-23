/**
 * Field actions (L6), field usage, exclusions and fix-after-create patterns (api/routes/field_usage.py; spec W3 section 13.2).
 * No user name is in any answer: only user groups and counts.
 */
import { v2Get, v2Send } from "./client";
import type { EvidenceRef } from "./process-evidence";

export type FieldActionKind = "create" | "change" | "delete";
/** A user group, never a user: SAP role class and user type with the events they made. */
export interface FieldRole { role_class: string; user_type: string; events: number }
export interface FieldAction {
  tcode: string; table: string; field: string; action: FieldActionKind; l5_id: string | null; l4_id: string | null;
  events: number; records: number; users: number; roles: FieldRole[]; first_at: string | null; last_at: string | null; in_dictionary: boolean;
}
export interface FieldActionList { evidence: EvidenceRef | null; items: FieldAction[]; next: string | null }
export interface FieldActionQuery { l5_id?: string; tcode?: string; table?: string; field?: string; outside_model?: boolean; limit?: number; after?: string }

export type UsageState = "used" | "written_not_read" | "filled_never_changed" | "unused" | "unknown";
export type ExclusionReason = "never_filled" | "never_changed_one_value" | "not_in_any_step";
export type ExclusionStatus = "pending" | "approved" | "rejected" | "withdrawn";
export interface Exclusion {
  id: string; system_id: string; module: string; table: string; field: string; reason: ExclusionReason;
  /** Counts and dates only. */
  evidence: Record<string, number | string | null>; status: ExclusionStatus; decided_by_label: string | null; decided_at: string | null; decision_note: string | null;
}
export interface FieldWriter { tcode: string; l5_id: string | null; events: number; last_at: string | null }
export interface FieldUsage {
  module: string; table: string; field: string; state: UsageState;
  write_events: number; write_objects: number; write_steps: number; read_steps: number; first_write_at?: string | null; last_write_at: string | null;
  total_rows: number | null; filled_rows: number | null; fill_rate: number | null; distinct_values: number | null; filled_recent?: number | null; recent_rows?: number | null; rule_count: number;
  excluded: boolean; exclusion: Exclusion | null;
  writers: FieldWriter[]; readers: string[]; actions?: FieldAction[];
}
export interface FieldUsageList { evidence: EvidenceRef | null; items: FieldUsage[]; next: string | null; counts: Partial<Record<UsageState, number>> }
export interface ExclusionDecision { ids: string[]; decision: "approve" | "reject"; note: string }
export interface DecideResult { updated: number; skipped: { id: string; reason: string }[] }

/** A repeated correction made in SAP after a record was created. */
export interface FixPattern {
  objectclas: string; table: string; field: string; pattern: "blank_then_filled" | "value_corrected";
  value_old: string | null; value_new: string | null; records: number; created_in_window: number; left_unfixed: number | null;
  median_days: number | null; same_user_share: number | null; by_role: Record<string, number>; tcode_create: string | null; tcode_change: string | null;
  sample_keys: string[]; proposal_id: string | null; days_window: number | null; window_months: number | null;
}
export interface FixPatternList { evidence: EvidenceRef | null; items: FixPattern[]; next: string | null }

const seg = (v: string) => encodeURIComponent(v);
export const getFieldActions = (systemId: string, q: FieldActionQuery): Promise<FieldActionList> => v2Get(`/systems/${seg(systemId)}/field-actions`, { ...q });
export const getFieldUsage = (systemId: string, q: { module: string; state?: UsageState; limit?: number; after?: string }): Promise<FieldUsageList> => v2Get(`/systems/${seg(systemId)}/field-usage`, { ...q });
export const getFieldUsageOf = (systemId: string, table: string, field: string): Promise<FieldUsage> => v2Get(`/systems/${seg(systemId)}/field-usage/${seg(table)}/${seg(field)}`);
export const getFieldExclusions = (systemId: string, q: { status?: ExclusionStatus; module?: string } = {}): Promise<{ items: Exclusion[] }> => v2Get(`/systems/${seg(systemId)}/field-exclusions`, { ...q });
export const proposeExclusions = (systemId: string): Promise<{ proposed: number; refreshed: number; skipped_reason: string | null }> => v2Send("POST", `/systems/${seg(systemId)}/field-exclusions/propose`);
export const decideExclusions = (b: ExclusionDecision): Promise<DecideResult> => v2Send("POST", "/field-exclusions/decide", b);
export const getFixAfterCreate = (systemId: string, q: { table?: string; limit?: number; after?: string } = {}): Promise<FixPatternList> => v2Get(`/systems/${seg(systemId)}/fix-after-create`, { ...q });
export const mineFixAfterCreate = (systemId: string, min_records?: number): Promise<{ source: string; patterns: number; proposed: number; refreshed: number; proposal_ids: string[]; skipped_reason?: string | null }> =>
  v2Send("POST", `/systems/${seg(systemId)}/fix-after-create/mine`, { min_records });
