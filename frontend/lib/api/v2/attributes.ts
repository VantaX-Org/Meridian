/**
 * Attributes from text (api/routes/attributes.py; Wave 5 spec sections 6 and 9.3). Aletheia runs on premises and is off by default.
 *   GET /attributes/status   POST /attributes/runs { module, version_id }   GET /attributes/runs?module   GET /attributes/runs/{id}
 *   GET /attributes/runs/{id}/items?status&target&outcome&limit&after   POST /attributes/items/decide
 *   POST /attributes/runs/{id}/accept-bulk { target, method }   GET /attributes/objects/{module}/{object_key:path}
 *   GET /attributes/runs/{id}/export (CSV)   GET /attributes/lexicon?module   PUT /attributes/lexicon/{id} { enabled }
 *   POST /attributes/runs answers 409 { detail: "classification_tables_missing", tables } or { detail: "run_already_active" }.
 *   POST .../accept-bulk answers 409 { detail: "sample_review_required", review } and 413 { detail: "too_many", count }.
 */
import { v2Get, v2Send } from "./client";
import type { GateReview } from "./rule-gate";

export type AttrOutcome = "proposed" | "review" | "conflict" | "ambiguous" | "unit_unknown" | "sample";
export type AttrStatus = "open" | "accepted" | "corrected" | "rejected" | "superseded";
export type AttrMethod = "allowed_value" | "number_unit" | "pattern" | "lexicon" | "model_span";
export interface ModelStatus { configured: boolean; kind: string | null; host: string | null; allowed: boolean; reason: string | null; reachable: boolean | null; model: string | null }
/** One text source of an object (sap/attr_sources.yaml): a description field, free-text fields or an uploaded file. */
export interface AttrSource { id: string; kind: "field" | "upload" | string; table?: string; field?: string; fields?: string[]; note?: string }
export interface AttrStatusResponse {
  enabled: boolean; model: ModelStatus;
  /** The objects that have text sources, each with them. */
  sources: { module: string; sources: AttrSource[] }[];
}
export interface AttrItem {
  /** Null for a proposal that only the run's file holds (GET /attributes/objects): it cannot be decided there. */
  id: string | null; object_key: string; target_kind: "characteristic" | "field"; target: string; target_name: string | null; value: string; unit: string | null;
  source: string; language: string | null; span_start: number; span_end: number; span_text: string | null; context_text: string | null;
  method: AttrMethod; confidence: number; confidence_basis: "prior" | "observed"; outcome: AttrOutcome; existing_value: string | null; status: AttrStatus;
}
export interface AttrRun {
  id: string; module: string; version_id: string; status: "queued" | "running" | "done" | "failed"; model_kind: string | null; model_name: string | null;
  counts: { texts?: number; distinct_texts?: number; proposed?: number; review?: number; conflict?: number; ambiguous?: number; unit_unknown?: number; gaps?: number; model_sent?: number; model_rejected?: number; left_in_artefact?: number; by_method?: Record<string, number> };
  /** On GET /attributes/runs/{id}: the steward decisions per (target, method) and the confidence in use. */
  calibration?: AttrCalibration[];
  sha256?: string | null; requested_by_label?: string | null;
  error: string | null; created_at: string; finished_at: string | null;
}
export interface AttrCalibration { target: string; method: string; decisions: number; accepted: number; confidence: number | null; basis: "prior" | "observed" }
export interface LexiconEntry { id: string; target: string; token: string; value: string; support: number; confidence: number; source: string; enabled: boolean }
export interface AttrItemPage { items: AttrItem[]; next: string | null; total: number }
export type Decision = { ids: string[]; action: "accept" | "correct" | "reject"; corrected?: { value: string; unit: string | null } | null };

const seg = (v: string) => encodeURIComponent(v);
export const getAttrStatus = (): Promise<AttrStatusResponse> => v2Get("/attributes/status");
export const listAttrRuns = (module: string): Promise<{ items: AttrRun[] }> => v2Get("/attributes/runs", { module });
export const getAttrRun = (runId: string): Promise<AttrRun> => v2Get(`/attributes/runs/${seg(runId)}`);
export const startAttrRun = (module: string, version_id: string | null): Promise<{ id: string; job_id: string }> => v2Send("POST", "/attributes/runs", { module, version_id });
/** The classification tables a 409 `classification_tables_missing` of a run start names, or null when the error is something else. */
export function missingTablesOf409(e: unknown): string[] | null {
  const r = (e as { response?: { status?: number; data?: { detail?: unknown; tables?: unknown } } } | null)?.response;
  return r?.status === 409 && r.data?.detail === "classification_tables_missing" && Array.isArray(r.data.tables) ? (r.data.tables as string[]) : null;
}
export const listLexicon = (module: string): Promise<{ items: LexiconEntry[] }> => v2Get("/attributes/lexicon", { module });
export const setLexiconEntry = (id: string, enabled: boolean): Promise<{ id: string; enabled: boolean }> => v2Send("PUT", `/attributes/lexicon/${seg(id)}`, { enabled });
export const listAttrItems = (runId: string, q: { status?: string; target?: string; outcome?: string; limit?: number; after?: string } = {}): Promise<AttrItemPage> => v2Get(`/attributes/runs/${seg(runId)}/items`, q);
export const decideAttrs = (d: Decision): Promise<{ updated: number; skipped: { id: string; reason: string }[]; batch_id: string | null }> => v2Send("POST", "/attributes/items/decide", { corrected: null, ...d });
export const acceptBulk = (runId: string, target: string, method: string): Promise<{ accepted: number; decided?: number; batch_id: string | null }> => v2Send("POST", `/attributes/runs/${seg(runId)}/accept-bulk`, { target, method });
export const getObjectAttrs = (module: string, objectKey: string): Promise<{ items: AttrItem[] }> => v2Get(`/attributes/objects/${seg(module)}/${objectKey.split("/").map(seg).join("/")}`);
/** The review a 409 `sample_review_required` of accept-bulk carries. */
export type { GateReview };

/** The tenant's text languages and classification class types for extraction (Wave 6 spec 7.3), with the values an untouched tenant reads. */
export interface ExtractSettings { text_languages: string[]; class_types: string[]; defaults: { text_languages: string[]; class_types: string[] } }
export type ExtractSettingsInput = Pick<ExtractSettings, "text_languages" | "class_types">;
/** GET /attributes/extract-settings (needs view). */
export const getExtractSettings = (): Promise<ExtractSettings> => v2Get("/attributes/extract-settings");
/** PUT /attributes/extract-settings (needs manage_settings). Answers 422 for a value that is not a language or class type. */
export const putExtractSettings = (body: ExtractSettingsInput): Promise<ExtractSettings> => v2Send("PUT", "/attributes/extract-settings", body);
