/**
 * Cleansing client: what the cleaning engine proposed, applied and rolled back.
 *
 * Endpoints (api/routes/cleaning.py):
 *   GET  /cleaning/metrics?period_type=weekly  (one snapshot per week and object of the queue by status, newest first;
 *        the weekly cleaning task in workers/scheduler.py writes them, so the weekly series is the one that exists)
 *   GET  /cleaning/queue?status=applied        (the applied proposals; each can be rolled back until its deadline)
 *   GET  /cleaning/audit                       (every decision on a proposal, newest first; needs the export permission)
 *   POST /cleaning/apply/{id}                  (marks an approved change as loaded in SAP; Meridian does not write to SAP
 *        here, and the approver cannot mark their own approval; needs the apply permission)
 *   POST /cleaning/rollback/{id}               (needs the apply permission)
 *   GET  /cleaning/export-options              (the objects and statuses in the queue with counts; needs export)
 *   GET  /cleaning/export/{format}?status=     (the load file: csv, xlsx, lsmw, bapi, idoc or sf_csv; needs export)
 *   GET  /cleaning/queue/safety                (each waiting proposal's new value checked against the SAP dictionary:
 *        safe or rejected by SAP with the reason, and totals)
 *   GET  /dedup/candidates                     (pairs the cleaning engine found to be the same record, still pending)
 *   POST /dedup/preview                        (the fields of both records side by side)
 *   POST /dedup/merge                          (keeps the survivor and merges the other into it; needs approve and a reason)
 *   POST /dedup/dismiss                        (not a duplicate: never proposed again; needs approve and a reason)
 *   GET  /cleansing/modes                      (Manual or Auto per object and rule; unlisted ones run in manual)
 *   PUT  /cleansing/modes                      (sets one; needs manage_settings)
 */
import { v2Get, v2Send } from "./client";
import type { BatchPropagation } from "./batches";
import { v2Download } from "./download";
import type { DdicEvidence } from "./dq-firewall";

export interface ExportOptions {
  object_types: { value: string; count: number }[];
  statuses: { value: string; count: number }[];
}
export const getExportOptions = (): Promise<ExportOptions> => v2Get("/cleaning/export-options");

export const EXPORT_FORMATS = ["csv", "xlsx", "lsmw", "bapi", "idoc", "sf_csv"] as const;
export type ExportFormat = (typeof EXPORT_FORMATS)[number];
const EXT: Record<ExportFormat, string> = { csv: "csv", xlsx: "xlsx", lsmw: "txt", bapi: "json", idoc: "json", sf_csv: "csv" };
/** Saves the load file for one status, across all objects unless one is named. Returns the saved file name. */
export const exportCleaning = (format: ExportFormat, status: string, objectType?: string): Promise<string> =>
  v2Download(`/cleaning/export/${format}`, { status, object_type: objectType }, `cleaning-${status}-${objectType || "all"}.${EXT[format]}`);

export interface CleaningMetric {
  period: string;
  period_type: string;
  object_type: string;
  detected: number;
  recommended: number;
  approved: number;
  rejected: number;
  applied: number;
  verified: number;
  rolled_back: number;
  auto_approved: number;
}

export type RecordData = Record<string, unknown> | null;

export interface CleaningItem {
  id: string;
  object_type: string;
  status: string;
  record_key: string;
  applied_at: string | null;
  rollback_deadline: string | null;
  record_data_before: RecordData;
  record_data_after: RecordData;
}

export interface CleaningAudit {
  id: string;
  action: string;
  actor_name: string | null;
  record_key: string | null;
  object_type: string | null;
  created_at: string;
}

export const getCleaningMetrics = () => v2Get<{ metrics: CleaningMetric[] }>("/cleaning/metrics", { period_type: "weekly" });
export const getAppliedCleaning = () => v2Get<{ items: CleaningItem[]; total: number }>("/cleaning/queue", { status: "applied", per_page: 100 });
export const getCleaningAudit = () => v2Get<{ items: CleaningAudit[]; total: number }>("/cleaning/audit", { per_page: 25 });
export const rollbackCleaning = (id: string) => v2Send<{ id: string; status: string }>("POST", `/cleaning/rollback/${encodeURIComponent(id)}`);

/*
 * Proposals still waiting for a decision (api/routes/cleaning.py):
 *   GET  /cleaning/queue/groups                 (the waiting proposals by run, object and what they do)
 *   GET  /cleaning/queue?status=&version_id=&kind=  (one group's proposals, or the approved ones)
 *   POST /cleaning/approve/{id}  {notes?, override_data?}  (needs approve; override_data is the approver's edit of the proposed value)
 *   POST /cleaning/reject/{id}   {reason}       (needs approve)
 *   POST /cleaning/bulk-approve  {version_id?, kind?, min_confidence?}  (one group at or above a confidence)
 *   POST /cleaning/apply/{id}                   (an approved proposal; needs apply)
 *   POST /ai/feedback                           (a rejection teaches Aletheia; needs ai_feedback)
 */
export interface CleaningGroup {
  version_id: string | null;
  object_type: string;
  kind: string;
  rule_name: string | null;
  /** NORM_UOM or NORM_DESC:<template id>:<version> for normalisation proposals; null for every other group. */
  check_id?: string | null;
  records: number;
  avg_confidence: number;
  confident: number;
  /** The object's auto-accept threshold (cleansing_modes); `confident` counts against it. */
  threshold?: number;
  run_label: string | null;
  run_at: string | null;
}

export interface Proposal extends CleaningItem {
  confidence: number | null;
  version_id: string | null;
  rule_id: string | null;
  priority: number | null;
  detected_at: string | null;
  merge_preview: RecordData;
  /** Who approved it; that person cannot mark it loaded (the API answers 403). Null when the scheduler approved it. */
  approved_by?: string | null;
}

export const WAITING = "detected,recommended";
/** The auto-accept threshold when no object or rule sets one (api/services/cleansing_mode.py DEFAULT_THRESHOLD). */
export const DEFAULT_THRESHOLD = 0.9;

/** One after-value of a waiting proposal, checked against the target system's ABAP Dictionary. */
export interface SafetyItem {
  id: string;
  record_key: string | null;
  object_type: string | null;
  /** The TABLE.FIELD checked; null when the key matched no single SAP field. */
  field: string | null;
  value: string | null;
  /** reject: SAP would refuse the value. unknown: not checked. */
  verdict: "safe" | "reject" | "unknown";
  reasons: string[];
  evidence?: DdicEvidence | null;
}

export interface SafetyReport {
  items: SafetyItem[];
  totals: { checked: number; safe: number; reject: number; unknown: number };
  /** More waiting proposals than the limit; only the first were checked. */
  truncated: boolean;
}

export const getCleaningSafety = () => v2Get<SafetyReport>("/cleaning/queue/safety");

export const getCleaningGroups = () => v2Get<{ groups: CleaningGroup[]; records: number; confident: number; runs: number }>("/cleaning/queue/groups");
/** GET /cleaning/queue/{id}/propagation: the other extensions and merged duplicates a proposal's fix also applies to. */
export const getCleaningPropagation = (id: string): Promise<BatchPropagation> => v2Get(`/cleaning/queue/${encodeURIComponent(id)}/propagation`);
export const getProposals = (p: { status: string; version_id?: string | null; kind?: string }) =>
  v2Get<{ items: Proposal[]; total: number }>("/cleaning/queue", { status: p.status, version_id: p.version_id ?? undefined, kind: p.kind, per_page: 50 });
const one = (verb: string, id: string, body?: unknown) => v2Send<{ id: string; status: string }>("POST", `/cleaning/${verb}/${encodeURIComponent(id)}`, body ?? {});
/** Approve one proposal. `override` is the approver's edit of the proposed value (field -> value): what gets applied. */
export const approveProposal = (id: string, override?: Record<string, string>) =>
  one("approve", id, override && Object.keys(override).length ? { override_data: override } : undefined);
export const rejectProposal = (id: string, reason: string) => one("reject", id, { reason });
export const applyProposal = (id: string) => one("apply", id);
export const approveGroup = (g: Pick<CleaningGroup, "version_id" | "kind">, min_confidence: number) =>
  v2Send<{ approved_count: number }>("POST", "/cleaning/bulk-approve", { version_id: g.version_id ?? undefined, kind: g.kind, min_confidence });
export const rejectGroup = (g: Pick<CleaningGroup, "version_id" | "kind">, reason: string) =>
  v2Send<{ rejected_count: number }>("POST", "/cleaning/bulk-reject", { version_id: g.version_id ?? undefined, kind: g.kind, reason });
export const sendAiFeedback = (queue_item_id: string, domain: string, correction_reason: string) =>
  v2Send<{ id: string; status: string }>("POST", "/ai/feedback", { queue_item_id, steward_decision: "reject", correction_reason, domain });

export interface DedupCandidate {
  id: string;
  object_type: string;
  record_key_a: string;
  record_key_b: string;
  match_score: number;
  match_method: string | null;
  match_fields: Record<string, { a?: string; b?: string; method?: string; score?: number }> | null;
  status: string;
  created_at: string | null;
}
export type MergePreview = Record<string, { a: string; b: string; survivor: string }>;

/** GET /dedup/candidates/{object_type}: the pending pairs of one object type (every score from 60 up, no paging). */
export const getDedupCandidatesFor = (objectType: string) => v2Get<{ items: DedupCandidate[]; total: number }>(`/dedup/candidates/${encodeURIComponent(objectType)}`);
export const getDedupCandidates = () => v2Get<{ items: DedupCandidate[]; total: number }>("/dedup/candidates", { per_page: 50 });
export const previewDedup = (c: Pick<DedupCandidate, "record_key_a" | "record_key_b" | "object_type">) =>
  v2Send<{ merge_preview: MergePreview }>("POST", "/dedup/preview", { record_key_a: c.record_key_a, record_key_b: c.record_key_b, object_type: c.object_type });
export const mergeDedup = (candidate_id: string, survivor_key: string, reason: string) =>
  v2Send<{ status: string; handover?: MergeHandover | null; pending_approval?: boolean; request_id?: string | null }>("POST", "/dedup/merge", { candidate_id, survivor_key, reason });
/** What a merge did to the loser: its open issues closed, its fixes carried to the survivor as a draft batch. */
export interface MergeHandover { issues_closed: number; fixes_carried: number; batch_id: string | null }
export const dismissDedup = (candidate_id: string, reason: string) =>
  v2Send<{ status: string }>("POST", "/dedup/dismiss", { candidate_id, reason });

export type CleanModeValue = "manual" | "auto";
export interface CleanModeRow { module: string; rule_id: string | null; mode: CleanModeValue; threshold?: number | null; set_at?: string | null; set_by?: string | null }
export interface CleanModes { default: CleanModeValue; default_threshold?: number; modes: CleanModeRow[] }
export const getCleanModes = (): Promise<CleanModes> => v2Get("/cleansing/modes");
/** Set a mode; `threshold` is the auto-accept confidence (0 to 1), left out for the default. */
export const putCleanMode = (module: string, mode: CleanModeValue, ruleId?: string, threshold?: number | null): Promise<CleanModeRow> =>
  v2Send("PUT", "/cleansing/modes", { module, mode, ...(ruleId ? { rule_id: ruleId } : {}), ...(threshold != null ? { threshold } : {}) });
/** The threshold a row runs at: its own, else the object row's, else the tenant default. */
export const thresholdOf = (m: CleanModes | undefined, module: string, ruleId?: string | null): number =>
  (ruleId ? m?.modes.find((r) => r.module === module && r.rule_id === ruleId)?.threshold : null)
  ?? m?.modes.find((r) => r.module === module && !r.rule_id)?.threshold ?? m?.default_threshold ?? DEFAULT_THRESHOLD;
/** GET /cleansing/threshold-suggestion: the threshold the tenant's own steward decisions support (fix_calibration). */
export interface ThresholdSuggestion { threshold: number; calibrated: boolean; n: number; kept: number | null; low: number | null; reason: string }
export const getThresholdSuggestion = (): Promise<ThresholdSuggestion> => v2Get("/cleansing/threshold-suggestion");
/** The object-level mode: the row with no rule id, else the default. */
/** The bar a steward-queue or match item must reach when its object sets none (api/services/cleansing_mode.py MATCH_THRESHOLD). */
export const MATCH_THRESHOLD = 0.85;
/** The object's own threshold (its row with no rule), else MATCH_THRESHOLD. */
export const matchThreshold = (m: CleanModes | undefined, module: string): number =>
  m?.modes.find((r) => r.module === module && !r.rule_id)?.threshold ?? MATCH_THRESHOLD;
export const objectMode = (m: CleanModes | undefined, module: string): CleanModeValue => m?.modes.find((r) => r.module === module && !r.rule_id)?.mode ?? m?.default ?? "manual";
