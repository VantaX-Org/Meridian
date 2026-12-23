/**
 * Rule precision and review queue client (api/routes/rule_precision.py, prefix /api/v1; spec W2 section 11.1).
 *   GET  /rule-precision, /rule-precision/{check_id}, /rule-precision/policy
 *   PUT  /rule-precision/policy               (admin; agrees the floor)
 *   POST /rule-demotions/{id}/confirm|restore|dismiss
 *   GET  /review-queue, /review-queue/summary; POST /review-queue/verdict
 * Nothing here demotes a rule without an agreed floor: the suggested 0.80 is a prompt, never applied.
 */
import { v2Get, v2Send } from "./client";

export type PrecisionState = "measured" | "unrated" | "shadow" | "proposed" | "advisory";
export type PrecisionMode = "off" | "shadow" | "on";
export type QueueReason = "unrated" | "near_floor" | "stratum" | "recheck";

export interface RulePrecision {
  check_id: string; module: string; severity: string | null; message: string | null; revision: number | null; rule_hash: string | null;
  real: number; reject: number; queue_real: number; n_eff: number; actors: number;
  precision: number | null; wilson_low: number | null; wilson_high: number | null;
  rated: boolean; state: PrecisionState; open_undecided: number; has_tuning_proposal: boolean; computed_at: string | null;
}
export interface PrecisionPolicy {
  floor: number | null; min_decisions: number; confidence: number; min_actors: number; bulk_cap: number;
  agreed_by_label: string | null; agreed_at: string | null; suggested_floor: number; target: number;
}
export interface PrecisionList { policy: PrecisionPolicy; mode: PrecisionMode; items: RulePrecision[]; next: string | null }
export interface Demotion {
  id: string; check_id: string; state: "shadow" | "proposed" | "advisory" | "restored" | "dismissed"; restore_reason: string | null;
  floor: number | null; precision: number | null; wilson_low: number | null; wilson_high: number | null; n_eff: number | null; actors: number | null;
  proposed_because: string | null; decided_by_label: string | null; note: string | null; created_at: string; ended_at: string | null;
}
export interface RevisionRow { revision: number; rule_hash: string; source: string; tenant_version: number | null; first_seen_at: string; real: number; reject: number; precision: number | null }
export interface RulePrecisionDetail { rule: RulePrecision; revisions: RevisionRow[]; demotions: Demotion[] }
/** Fields left out keep their value; the floor is the one that must be agreed. */
export interface PolicyBody { floor?: number | null; min_decisions?: number; confidence?: number; min_actors?: number; bulk_cap?: number }
export interface QueueItem {
  id: string; issue_id: string; check_id: string; rule_message: string | null; module: string; record_key: string; stratum: string | null;
  reason: QueueReason; field_values: Record<string, string | null> | null; assigned_to: string | null; created_at: string;
}
export interface QueueList { items: QueueItem[]; next: string | null; total: number }
export interface QueueSummary { pending: number; mine: number; rules: number; by_reason: Record<QueueReason, number> }
export interface QueueQuery { mine?: boolean; check_id?: string; status?: string; limit?: number; after?: string }
export interface VerdictResult { updated: number; skipped: { id: string; reason: string }[] }

const seg = (v: string) => encodeURIComponent(v);

export const getRulePrecision = (q: { state?: PrecisionState; module?: string; limit?: number; after?: string } = {}): Promise<PrecisionList> => v2Get("/rule-precision", { ...q });
export const getRulePrecisionOf = (checkId: string): Promise<RulePrecisionDetail> => v2Get(`/rule-precision/${seg(checkId)}`);
export const getPrecisionPolicy = (): Promise<PrecisionPolicy> => v2Get("/rule-precision/policy");
export const putPrecisionPolicy = (b: PolicyBody): Promise<PrecisionPolicy> => v2Send("PUT", "/rule-precision/policy", b);
export const confirmDemotion = (id: string): Promise<Demotion> => v2Send("POST", `/rule-demotions/${seg(id)}/confirm`);
export const restoreDemotion = (id: string, note: string): Promise<Demotion> => v2Send("POST", `/rule-demotions/${seg(id)}/restore`, { note });
export const dismissDemotion = (id: string, note: string): Promise<Demotion> => v2Send("POST", `/rule-demotions/${seg(id)}/dismiss`, { note });
export const getReviewQueue = (q: QueueQuery = {}): Promise<QueueList> => v2Get("/review-queue", { ...q });
export const getReviewQueueSummary = (): Promise<QueueSummary> => v2Get("/review-queue/summary");
export const postQueueVerdict = (ids: string[], verdict: "real" | "skip", note = ""): Promise<VerdictResult> => v2Send("POST", "/review-queue/verdict", { ids, verdict, note });
