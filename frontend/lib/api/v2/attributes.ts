/**
 * Attributes from text (api/routes/attributes.py; Wave 5 spec sections 6 and 9.3). Aletheia runs on premises and is off by default.
 *   GET /attributes/status   POST /attributes/runs { module, version_id }   GET /attributes/runs?module   GET /attributes/runs/{id}
 *   GET /attributes/runs/{id}/items?status&target&outcome&limit&after   POST /attributes/items/decide
 *   POST /attributes/runs/{id}/accept-bulk { target, method }   GET /attributes/objects/{module}/{object_key:path}
 */
import { v2Get, v2Send } from "./client";
import type { GateReview } from "./rule-gate";

export type AttrOutcome = "proposed" | "review" | "conflict" | "ambiguous" | "unit_unknown" | "sample";
export type AttrStatus = "open" | "accepted" | "corrected" | "rejected" | "superseded";
export type AttrMethod = "allowed_value" | "number_unit" | "pattern" | "lexicon" | "model_span";
export interface ModelStatus { configured: boolean; kind: string | null; host: string | null; allowed: boolean; reason: string | null; reachable: boolean | null; model: string | null }
export interface AttrSource { id?: string; module?: string; kind?: string; label: string; table?: string | null; field?: string | null }
export interface AttrStatusResponse {
  enabled: boolean; model: ModelStatus; sources: AttrSource[];
  /** Tables the classification read needs and the extraction does not hold. Optional: not in the section 9.3 list. */
  missing_tables?: string[];
}
export interface AttrItem {
  id: string; object_key: string; target_kind: "characteristic" | "field"; target: string; target_name: string | null; value: string; unit: string | null;
  source: string; language: string | null; span_start: number; span_end: number; span_text: string | null; context_text: string | null;
  method: AttrMethod; confidence: number; confidence_basis: "prior" | "observed"; outcome: AttrOutcome; existing_value: string | null; status: AttrStatus;
  /** How many steward decisions the observed confidence rests on. Optional. */
  decisions?: number;
}
export interface AttrRun {
  id: string; module: string; version_id: string; status: "queued" | "running" | "done" | "failed"; model_kind: string | null; model_name: string | null;
  counts: { texts?: number; proposed?: number; review?: number; conflict?: number; ambiguous?: number; gaps?: number; model_sent?: number; model_rejected?: number; by_method?: Record<string, number> };
  calibration?: { target: string; method: string; decisions: number; acceptance: number | null }[];
  error: string | null; created_at: string; finished_at: string | null;
}
export interface AttrItemPage { items: AttrItem[]; next: string | null; total: number }
export type Decision = { ids: string[]; action: "accept" | "correct" | "reject"; corrected?: { value: string; unit: string | null } | null };

const seg = (v: string) => encodeURIComponent(v);
export const getAttrStatus = (): Promise<AttrStatusResponse> => v2Get("/attributes/status");
export const listAttrRuns = (module: string): Promise<{ items: AttrRun[] }> => v2Get("/attributes/runs", { module });
export const startAttrRun = (module: string, version_id: string | null): Promise<{ id: string; job_id: string }> => v2Send("POST", "/attributes/runs", { module, version_id });
export const listAttrItems = (runId: string, q: { status?: string; target?: string; outcome?: string; limit?: number; after?: string } = {}): Promise<AttrItemPage> => v2Get(`/attributes/runs/${seg(runId)}/items`, q);
export const decideAttrs = (d: Decision): Promise<{ updated: number; skipped: { id: string; reason: string }[]; batch_id: string | null }> => v2Send("POST", "/attributes/items/decide", { corrected: null, ...d });
export const acceptBulk = (runId: string, target: string, method: string): Promise<{ accepted: number; batch_id: string | null }> => v2Send("POST", `/attributes/runs/${seg(runId)}/accept-bulk`, { target, method });
export const getObjectAttrs = (module: string, objectKey: string): Promise<{ items: AttrItem[] }> => v2Get(`/attributes/objects/${seg(module)}/${objectKey.split("/").map(seg).join("/")}`);
/** The review a 409 `sample_review_required` of accept-bulk carries. */
export type { GateReview };
