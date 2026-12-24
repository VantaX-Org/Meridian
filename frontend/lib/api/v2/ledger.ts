/**
 * Decision ledger client (api/routes/ledger.py and api/routes/decision_reviews.py, prefix /api/v1).
 *   GET  /ledger/records/{module}/{record_key}   (every decision on one record, oldest first)
 *   GET  /ledger/head                            (the chain head and the last anchored position)
 *   GET  /ledger/carry-forward/{version_id}      (what carry-forward did on one run; 404 when the run predates tracking)
 *   GET  /decision-reviews, /decision-reviews/summary
 *   POST /decision-reviews/resolve               (confirm, revise or dismiss one or more reviews)
 * Hashes of input values are never sent to the browser.
 */
import { v2Get, v2Send } from "./client";

export type LedgerDecision = "accept" | "fix_value" | "reject" | "waive" | "withdraw" | "reopen";
export type LedgerOrigin = "steward" | "approval" | "carry" | "input_changed" | "review" | "undo" | "backfill" | "anchor";

export interface LedgerRow {
  seq: number;
  decision: LedgerDecision;
  origin: LedgerOrigin;
  reason: string | null;
  module: string;
  check_id: string;
  grain: string | null;
  record_key: string | null;
  field_set: string[];
  field: string | null;
  value_before: string | null;
  value_after: string | null;
  note: string | null;
  /** True when the decision is tied to the values it judged. */
  anchored: boolean;
  snapshot_version_id: string | null;
  rule_hash: string | null;
  actor_label: string;
  approver_label: string | null;
  decided_at: string;
  row_hash: string;
}

export interface LedgerHead { last_seq: number; last_hash: string; anchored_seq: number | null; anchored_at: string | null }

export interface CarryForward {
  /** shadow computes and reports and changes nothing; on reopens decisions whose values changed. */
  mode: "off" | "shadow" | "on";
  considered: number;
  carried: number;
  reapplied: number;
  reopened: number;
  anchored: number;
  unanchored: number;
  rule_changed: number;
  ledger_seq_at: number | null;
}

export type ReviewKind = "input_changed" | "source_edit";
export type ReviewStatus = "open" | "shadow" | "confirmed" | "revised" | "dismissed" | "superseded";

export interface Review {
  id: string;
  kind: ReviewKind;
  status: ReviewStatus;
  module: string;
  check_id: string;
  rule_message: string | null;
  grain: string | null;
  record_key: string;
  decision: LedgerDecision;
  decided_at: string;
  decided_by: string | null;
  /** Field to value, masked as the finding record keeps them. */
  before_values: Record<string, string | null> | null;
  after_values: Record<string, string | null> | null;
  changed_fields: string[];
  /** Source edits only: true when a field the rule reads was changed, false when only other fields were, null when no field detail was read. */
  judged_field_changed?: boolean | null;
  /** Source edits only: whether the change came before or after the decision. */
  timing: "before_decision" | "after_decision" | "unknown" | null;
  match: "record" | "object" | null;
  changed_by: string | null;
  changed_tcode: string | null;
  changed_at: string | null;
  change_count: number | null;
  version_id: string | null;
  issue_id: string | null;
  created_at: string;
}

export interface ReviewList { items: Review[]; next: string | null; total: number }
export interface ReviewSummary { open: { input_changed: number; source_edit: number }; mine: number; shadow: number; oldest_at: string | null }
export interface ReviewQuery { kind?: ReviewKind; status?: ReviewStatus; module?: string; mine?: boolean; judged?: boolean; limit?: number; after?: string }
export type ReviewAction = "confirm" | "revise" | "dismiss";
export interface ResolveResult { updated: number; skipped: { id: string; reason: string }[] }

const seg = (v: string) => encodeURIComponent(v);

export const getLedgerTrail = (module: string, recordKey: string): Promise<{ items: LedgerRow[] }> => v2Get(`/ledger/records/${seg(module)}/${seg(recordKey)}`);
export const getLedgerHead = (): Promise<LedgerHead> => v2Get("/ledger/head");
export const getCarryForward = (versionId: string): Promise<CarryForward> => v2Get(`/ledger/carry-forward/${seg(versionId)}`);
export const getDecisionReviews = (q: ReviewQuery = {}): Promise<ReviewList> => v2Get("/decision-reviews", { ...q });
export const getDecisionReviewSummary = (): Promise<ReviewSummary> => v2Get("/decision-reviews/summary");
export const postResolveReviews = (ids: string[], action: ReviewAction, note: string): Promise<ResolveResult> =>
  v2Send("POST", "/decision-reviews/resolve", { ids, action, note });
