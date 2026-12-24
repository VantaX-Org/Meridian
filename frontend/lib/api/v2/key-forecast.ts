/**
 * Key and number collision forecast client (api/routes/key_forecasts.py, prefix /api/v1; spec W2 section 11.2).
 * Forecasts are read only against sealed snapshots; the mapping is a file, nothing is written to SAP.
 */
import { v2Download } from "./download";
import { v2Get, v2Send } from "./client";

export type ScenarioKind = "system" | "company_code" | "plant";
export type KeyObjectId = "material" | "customer" | "vendor" | "business_partner";
export type CollisionClass = "free" | "same_object" | "different_object" | "duplicate_of";
export type RangeState = "fits_external" | "in_internal_issued" | "in_internal_ahead" | "outside_all" | "unchecked_by_config" | "unresolved";
export type Strategy = "keep" | "offset" | "external_range" | "renumber_internal";
export type Evidence = "golden_cluster" | "match_score" | "pair_constraint" | "identity_fields" | "fuzzy_score" | "none";
export type OverrideAction = "map_to_existing" | "new_number" | "keep" | "exclude";
export type Decision = "proposed" | "confirmed" | "rejected";
export type ViolationCode = "two_sources_one_target" | "target_exists" | "key_too_long" | "target_in_internal_ahead" | "decision_missing" | "group_without_rule";

export interface ScenarioSource { system_id: string; version_id?: string | null; org?: string[] }
export interface ScenarioBody { name: string; kind: ScenarioKind; target: { system_id: string; version_id?: string | null; org?: string }; sources: ScenarioSource[]; objects: KeyObjectId[] }
export interface ObjectSummary {
  keys: number; free: number; same_object: number; different_object: number; duplicate_of: number;
  range_state: Record<RangeState, number>; needs_decision: number; base_unit_differs?: number;
  per_system?: Record<string, unknown>; skipped?: "same_system" | "tables_missing";
}
export interface RangeOverlap { source_system_id: string; source_range: string; source_extern: boolean; source_issued_to: number | null; target_issued_to: number | string | null; from: number; to: number }
export interface RangeRow {
  object: string; NRRANGENR: string; EXTERNIND: string | null; FROMNUMBER: string; TONUMBER: string; issued_to: number | string | null; left: number | null;
  rate: number | null; rate_basis: "nriv_delta" | "created_dates" | null; months_left: number | null; incoming: number; left_after: number | null; months_left_after: number | null;
  overlaps: RangeOverlap[]; source_system_id?: string | null;
}
export interface SegmentRow { table: string; both: number; source_only: number; target_only: number; fields: { field: string; differing: number }[]; comparable: boolean; reason: string | null; source_system_id?: string; object?: string }
export interface Coverage {
  tables_missing: { system_id: string; table: string; object: string }[];
  ranges_unresolved: { object: string; system_id: string; group_value: string }[];
  identity_fields_missing: { object: string; field: string; system_id: string }[];
  range_exhausted?: unknown[];
  nriv_not_read?: { system_id: string; object: string; range_object: string }[];
  /** Clashing keys over the scoring cap, kept in their earlier class (Wave 6). */
  fuzzy_not_scored?: number;
  /** Clashing keys not scored because the object's domain has no active match rule (Wave 6). */
  fuzzy_unavailable?: number;
}
export interface Run {
  id: string; scenario_id: string; status: "queued" | "running" | "done" | "failed"; inputs: unknown;
  summary: Record<string, ObjectSummary> | null; ranges: RangeRow[] | null;
  segments: { objects?: Record<string, { tables: SegmentRow[] }> } | null;
  coverage: Coverage | null;
  result_sha256: string | null; error: string | null; requested_by_label: string | null; created_at: string; finished_at: string | null;
}
export interface Scenario {
  id: string; name: string; kind: ScenarioKind; status: "draft" | "forecast" | "agreed" | "archived";
  target: { system_id: string; version_id: string | null; org: string | null }; sources: ScenarioSource[]; objects: KeyObjectId[];
  agreed_by_label: string | null; agreed_at: string | null; created_at: string; updated_at: string; latest_run?: Run | null;
}
export interface Collision {
  source_system_id: string; source_key: string; group_value: string; class: CollisionClass; target_key: string | null; evidence: Evidence;
  fields_compared: number | null; fields_equal: number | null; range_state: RangeState; reached_in_months: number | null;
  strategy: Strategy | null; proposed_target_key: string | null; needs_decision: boolean; override: CollisionOverride | null;
  /** The match score when the evidence is fuzzy_score, else null. Absent on an older API. */
  score?: number | null;
}
export interface MappingRule { id: string; object: string; source_system_id: string; group_value: string; strategy: Strategy; params: Record<string, unknown>; basis: { records?: number; collisions?: number } | null; status: Decision; proposed_by_label: string | null; decided_by_label: string | null }
export type CollisionOverride = Pick<Override, "id" | "action" | "target_key" | "origin" | "status" | "note">;
export interface Override { id: string; object: string; source_system_id: string; source_key: string; action: OverrideAction; target_key: string | null; origin: "forecast" | "steward" | "merge"; status: Decision; note: string | null; merge_event_id?: string | null; proposed_by_label?: string | null; decided_by_label: string | null }
export interface Violation { code: ViolationCode | string; count: number; examples: string[] }
export interface Validation { ok: boolean; violations: Violation[] }
export interface DecideResult { updated: number; skipped: { id: string; reason: string }[] }
export interface MergeImpact { cross_system: boolean; scenarios: { id: string; name: string; source_key: string; target_key: string }[] }

const seg = (v: string) => encodeURIComponent(v);
const S = "/key-forecasts";

export const getScenarios = (): Promise<{ items: Scenario[] }> => v2Get(`${S}/scenarios`);
export const createScenario = (b: ScenarioBody): Promise<Scenario> => v2Send("POST", `${S}/scenarios`, b);
export const getScenario = (id: string): Promise<Scenario> => v2Get(`${S}/scenarios/${seg(id)}`);
export const patchScenario = (id: string, b: Partial<ScenarioBody> & { status?: "archived" }): Promise<Scenario> => v2Send("PATCH", `${S}/scenarios/${seg(id)}`, b);
export const runForecast = (id: string): Promise<{ run_id: string; job_id: string }> => v2Send("POST", `${S}/scenarios/${seg(id)}/run`);
export const getForecastRun = (runId: string): Promise<Run> => v2Get(`${S}/runs/${seg(runId)}`);
export const getCollisions = (runId: string, q: { object: string; class?: CollisionClass; group?: string; needs_decision?: boolean; limit?: number; after?: string }): Promise<{ items: Collision[]; next: string | null }> =>
  v2Get(`${S}/runs/${seg(runId)}/collisions`, { ...q });
export const getSegments = (runId: string, q: { table?: string; side?: "both" | "source" | "target"; limit?: number; after?: string } = {}): Promise<{ tables: SegmentRow[]; items: { source_system_id: string; key: string[]; side: "both" | "source" | "target"; fields_differing: number }[]; next: string | null }> =>
  v2Get(`${S}/runs/${seg(runId)}/segments`, { ...q });
export const getMappingRules = (id: string): Promise<{ items: MappingRule[] }> => v2Get(`${S}/scenarios/${seg(id)}/rules`);
export const putMappingRule = (id: string, b: { object: string; source_system_id: string; group_value: string; strategy: Strategy; params: Record<string, unknown> }): Promise<MappingRule> => v2Send("PUT", `${S}/scenarios/${seg(id)}/rules`, b);
export const decideMappingRules = (ids: string[], decision: "confirm" | "reject"): Promise<DecideResult> => v2Send("POST", `${S}/rules/decide`, { ids, decision });
export const getOverrides = (id: string, q: { object?: string; status?: Decision; limit?: number; after?: string } = {}): Promise<{ items: Override[]; next: string | null }> => v2Get(`${S}/scenarios/${seg(id)}/overrides`, { ...q });
export const putOverride = (id: string, b: { object: string; source_system_id: string; source_key: string; action: OverrideAction; target_key?: string; note?: string }): Promise<Override> => v2Send("PUT", `${S}/scenarios/${seg(id)}/overrides`, b);
export const decideOverrides = (ids: string[], decision: "confirm" | "reject"): Promise<DecideResult> => v2Send("POST", `${S}/overrides/decide`, { ids, decision });
export const validateScenario = (id: string): Promise<Validation> => v2Send("POST", `${S}/scenarios/${seg(id)}/validate`);
export const agreeScenario = (id: string): Promise<Scenario> => v2Send("POST", `${S}/scenarios/${seg(id)}/agree`);
export const downloadMapping = (id: string, object: string, format: "csv" | "parquet" = "csv"): Promise<string> => v2Download(`${S}/scenarios/${seg(id)}/mapping`, { object, format }, `key-mapping-${object}.${format}`);
export const getMergeImpact = (q: { domain: string; survivor: string; merged: string }): Promise<MergeImpact> => v2Get(`${S}/merge-impact`, { ...q });
