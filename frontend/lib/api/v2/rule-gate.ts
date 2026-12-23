/**
 * Precision gate and intent check (api/routes/rule_gate.py and api/routes/rule_authoring.py; Wave 5 spec sections 9.1 and 9.2).
 *   GET  /rule-gate/reviews?status&module&source&limit&after   POST /rule-gate/reviews { source, source_ref }
 *   GET  /rule-gate/reviews/{id}   POST .../answers { answers }   POST .../top-up   POST .../close
 *   POST .../switch-off   GET/PUT /rule-gate/thresholds
 *   POST /rule-authoring/drafts/{id}/intent { description }   GET /rule-authoring/intent/{id}
 *   POST /rule-authoring/intent/{id}/answers   POST /rule-authoring/intent/{id}/approve { read_rule_text }   GET /rules/{id}/tests
 * A 409 `sample_review_required` carries the review (top-level `{detail, review}`; the layers route nests it); `reviewOf409` reads both.
 */
import { v2Get, v2Send } from "./client";

export type GateSource = "learned" | "promotion" | "authored" | "lifecycle" | "pack" | "extractor";
export type GateStatus = "sampling" | "open" | "passed" | "provisional" | "failed" | "revoked" | "grandfathered" | "error";
/** The statuses under which a rule may go live (api/services/rule_gate.PASSING). */
export const PASSING: readonly GateStatus[] = ["passed", "provisional", "grandfathered"];
export type Verdict = "correct" | "wrong" | "unsure";
/** The gate mode, in the words of MERIDIAN_RULE_GATE (api/config.py) everywhere: off, advise, enforce. */
export type GateMode = "enforce" | "advise" | "off";
export const gateMode = (m: string | null | undefined): GateMode => (m === "off" ? "off" : m === "advise" ? "advise" : "enforce");

export interface Thresholds { sample: number; min_low: number; min_precision: number; min_evidence: number; provisional_days: number }
/** GET and PUT /rule-gate/thresholds: the five values flat, their defaults, and the gate mode. */
export interface ThresholdsResponse extends Thresholds { defaults: Thresholds; mode: GateMode }
export interface GateSample {
  id: string; ordinal: number; grain: string | null; record_key: string | null; field_values: Record<string, string | null>;
  origin: string; verdict: Verdict | null; note: string | null; verdict_by_label: string | null;
}
export interface GateReview {
  id: string; source: GateSource; source_ref: string; module: string; rule_id: string | null; rule_message: string | null; status: GateStatus;
  population: number | null; hits: number | null; sample_size: number; census: boolean;
  strata: { field: string; groups_total: number; groups_in_sample: number } | null;
  correct: number; wrong: number; unsure: number; open: number; precision: number | null; precision_low: number | null;
  thresholds: Thresholds | null; reason: string | null; version_id: string | null; created_by_label: string | null; closed_by_label: string | null;
  created_at: string; closed_at: string | null;
  /** True when the gate is in `advise` mode and the review did not pass: the rule is allowed through. */
  advice?: boolean | null;
}
/** A review that was topped up once holds samples of origin `top_up`; the API answers 409 to a second top-up. */
export const toppedUp = (r: Pick<GateReviewDetail, "samples">): boolean => r.samples.some((s) => s.origin === "top_up");
export interface GateReviewDetail extends GateReview { samples: GateSample[] }
export interface GateReviewList { items: GateReview[]; next: string | null; open: number }
/** The `precision` key learned-rule review items gain (api/services/learned_rule_review). */
export interface PrecisionBlock { status: GateStatus; precision: number | null; precision_low: number | null; sample_size: number; correct: number; wrong: number; review_id: string }
/** The `gate` object a promotion preview row gains. */
export interface PromotionGate { review_id: string; status: GateStatus; precision: number | null; precision_low: number | null; sample_size: number }

export type Answer = { sample_id: string; verdict: Verdict; note?: string };
const seg = (v: string) => encodeURIComponent(v);

export const listReviews = (q: { status?: string; module?: string; source?: string; limit?: number; after?: string } = {}): Promise<GateReviewList> => v2Get("/rule-gate/reviews", q);
export const getReview = (id: string): Promise<GateReviewDetail> => v2Get(`/rule-gate/reviews/${seg(id)}`);
/** The sources a person can start a review for (api/routes/rule_gate.py StartIn); `pack` and `extractor` reviews open themselves. */
export type StartableSource = "learned" | "promotion" | "authored" | "lifecycle";
export const startReview = (source: StartableSource, source_ref: string): Promise<GateReview> => v2Send("POST", "/rule-gate/reviews", { source, source_ref });
export const answerReview = (id: string, answers: Answer[]): Promise<{ answered: number; open: number }> => v2Send("POST", `/rule-gate/reviews/${seg(id)}/answers`, { answers });
export const topUpReview = (id: string): Promise<GateReview> => v2Send("POST", `/rule-gate/reviews/${seg(id)}/top-up`);
export const closeReview = (id: string): Promise<GateReview> => v2Send("POST", `/rule-gate/reviews/${seg(id)}/close`);
/** A grandfathered rule whose review failed: the reviewer confirms it is switched off. */
export const switchOffReview = (id: string): Promise<GateReview> => v2Send("POST", `/rule-gate/reviews/${seg(id)}/switch-off`);
export const getThresholds = (): Promise<ThresholdsResponse> => v2Get("/rule-gate/thresholds");
export const setThresholds = (v: Partial<Thresholds>): Promise<ThresholdsResponse> => v2Send("PUT", "/rule-gate/thresholds", v);

/** The review a 409 `sample_review_required` carries, or null when the error is something else. Two shapes: the gate's own
 *  routes answer top-level `{detail, review}`; the layers route (an HTTPException) nests it as `{detail: {detail, review}}`. */
export function reviewOf409(e: unknown): GateReview | null {
  const r = (e as { response?: { status?: number; data?: { detail?: unknown; review?: unknown } } } | null)?.response;
  if (r?.status !== 409) return null;
  const d = r.data as { detail?: unknown; review?: GateReview } | undefined;
  if (d?.review && (d.detail === "sample_review_required" || d.detail === undefined)) return d.review;
  const inner = d?.detail as { detail?: unknown; review?: GateReview } | undefined;
  return inner && typeof inner === "object" && inner.detail === "sample_review_required" ? (inner.review ?? null) : null;
}

/* ---- intent check ---- */
export type IntentStatus = "building" | "open" | "approved" | "mismatch" | "stale" | "error";
export type TestKind = "real_fail" | "real_pass" | "out_of_scope" | "derived_fail";
export type Expected = "fail" | "pass" | "out_of_scope";
export interface RuleTest {
  id: string; kind: TestKind; grain: string | null; record_key: string | null; field_values: Record<string, string | null>;
  change_note: string | null; actual: Expected | null; expected: Expected | null; answered_by_label: string | null;
}
export interface IntentCheck {
  id: string; draft_id: string; module: string; description: string; paraphrase: string | null; paraphrase_complete: boolean | null; status: IntentStatus;
  version_id: string | null; gate_review_id: string | null; created_by_label: string | null; approved_by_label: string | null;
  /** The rule as YAML text, shown when the reading is incomplete. */
  rule_text?: string | null;
}
export interface IntentDetail extends IntentCheck {
  tests: RuleTest[];
  /** Answers of the earlier check of the same draft that disagreed with the engine. */
  previous_mismatches?: { kind: TestKind; expected: Expected | null; actual: Expected | null; change_note: string | null }[];
}
export interface RuleTestList { items: RuleTest[]; last_replay: { at: string | null; ok: boolean | null; tests: number | null; changed: number | null; stale: number | null } | null }

export const startIntent = (draftId: string, description: string): Promise<IntentCheck> => v2Send("POST", `/rule-authoring/drafts/${seg(draftId)}/intent`, { description });
export const getIntent = (id: string): Promise<IntentDetail> => v2Get(`/rule-authoring/intent/${seg(id)}`);
export const answerIntent = (id: string, answers: { test_id: string; expected: Expected }[]): Promise<{ answered: number; open: number; mismatches: string[] }> => v2Send("POST", `/rule-authoring/intent/${seg(id)}/answers`, { answers });
export const approveIntent = (id: string, read_rule_text: boolean): Promise<{ intent: IntentCheck; review: GateReview }> => v2Send("POST", `/rule-authoring/intent/${seg(id)}/approve`, { read_rule_text });
export const getRuleTests = (ruleId: string): Promise<RuleTestList> => v2Get(`/rules/${seg(ruleId)}/tests`);
/** A person changes the expected answer of one stored test. */
export const reanswerRuleTest = (ruleId: string, testId: string, expected: Expected): Promise<unknown> => v2Send("POST", `/rules/${seg(ruleId)}/tests/${seg(testId)}/answer`, { expected });
