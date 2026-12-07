/**
 * The rules library (/rules): every rule of the tenant across objects, the drafts, suppressions and the verbs on
 * them. All existing endpoints: GET /rules, GET /rules/coverage/{module}, PATCH /rules/{id}, GET and DELETE
 * /rule-suppressions, POST /rule-suppressions (object.ts suppressRule), and /rule-authoring/*. In fixture mode the
 * answers come from fixtures/sys6b.ts.
 */
import { v2Get, v2Send } from "./client";
import type { Rule, ModuleCoverage, RuleSuppression, RulesSummaryItem, CustomRuleDraft, DryRunResult } from "@/lib/api/rules";
import type { GeneratedRule, PublishedDraftRule, RuleAuthoringBody, RuleDraftDryRun, SavedDraft, RuleGenerateBody } from "@/lib/api/rule-authoring";
import type { RuleDraft } from "./object";

export type { Rule, ModuleCoverage, RuleSuppression, RulesSummaryItem, CustomRuleDraft, DryRunResult, GeneratedRule, PublishedDraftRule, RuleAuthoringBody, RuleDraftDryRun, SavedDraft, RuleDraft };

export interface RuleList {
  rules: Rule[];
  total: number;
}

/** GET /rules, page by page (the API answers at most 1000 per call) until every rule of the tenant is read. */
export async function getRuleList(): Promise<RuleList> {
  const first = await v2Get<RuleList>("/rules", { limit: 1000, offset: 0 });
  // Pages by offset into total, not rows received: an object-scoped caller's pages come back filtered, often short.
  const offsets: number[] = [];
  for (let o = 1000; o < first.total; o += 1000) offsets.push(o);
  const pages = await Promise.all(offsets.map((offset) => v2Get<RuleList>("/rules", { limit: 1000, offset })));
  return { rules: [first, ...pages].flatMap((p) => p.rules), total: first.total };
}

/** GET /rules/coverage/{module}: the rules of one object with their check class and dimension. */
export const getModuleRules = (module: string): Promise<ModuleCoverage> => v2Get<ModuleCoverage>(`/rules/coverage/${encodeURIComponent(module)}`);

/** PATCH /rules/{id}: enable or disable a rule for this tenant. Needs manage_rules. */
export const setRuleEnabled = (id: string, enabled: boolean): Promise<Rule> => v2Send<Rule>("PATCH", `/rules/${encodeURIComponent(id)}`, { enabled });

export const getSuppressions = (): Promise<{ suppressions: RuleSuppression[] }> => v2Get("/rule-suppressions", { include_expired: false });
export const endSuppression = (id: string): Promise<void> => v2Send<void>("DELETE", `/rule-suppressions/${encodeURIComponent(id)}`);

/** GET /rule-authoring/drafts without a module: every draft of the tenant. Needs manage_rules. */
export async function getAllDrafts(): Promise<RuleDraft[]> {
  const res = await v2Get<{ items: RuleDraft[] }>("/rule-authoring/drafts");
  return res.items;
}
export const generateDraft = (body: RuleGenerateBody): Promise<GeneratedRule> => v2Send("POST", "/rule-authoring/generate", body);
export const dryRunDraftBody = (body: RuleAuthoringBody): Promise<RuleDraftDryRun> => v2Send("POST", "/rule-authoring/dry-run", body);
export const createDraft = (body: RuleAuthoringBody): Promise<SavedDraft> => v2Send("POST", "/rule-authoring/drafts", body);
export const updateDraft = (id: string, body: RuleAuthoringBody): Promise<SavedDraft> => v2Send("PUT", `/rule-authoring/drafts/${encodeURIComponent(id)}`, body);
export const deleteDraft = (id: string): Promise<void> => v2Send<void>("DELETE", `/rule-authoring/drafts/${encodeURIComponent(id)}`);
export const publishDraftById = (id: string): Promise<PublishedDraftRule> => v2Send("POST", `/rule-authoring/drafts/${encodeURIComponent(id)}/publish`);

/* ---- Tenant versions of a rule: draft, review, approve, retire (applies from the next analysis run) ---- */
export type RuleVersionState = "draft" | "in_review" | "active" | "retired";
export interface RuleVersionDiff {
  rule_id: string;
  from: string;
  to: string;
  diff: string;
}
export const createRuleVersion = (id: string, body: Record<string, unknown>, note: string): Promise<unknown> => v2Send("POST", `/rules/${encodeURIComponent(id)}/versions`, { body, note: note || null });
export const getRuleVersionDiff = (id: string, version: number): Promise<RuleVersionDiff> => v2Get(`/rules/${encodeURIComponent(id)}/versions/${version}/diff`);
export const transitionRuleVersion = (id: string, version: number, to: RuleVersionState, note?: string): Promise<unknown> =>
  v2Send("POST", `/rules/${encodeURIComponent(id)}/versions/${version}/transition`, { to, note: note || null });

/* ---- Migration scenarios: which shipped rules matter for each S/4HANA path (GET /rules/migration-scenarios) ---- */
export type MigrationScenarioId = "new_implementation" | "system_conversion" | "selective_transition" | "carve_out";
export type MigrationRelevance = "required" | "recommended" | "not_applicable";
export interface MigrationCounts {
  required: number;
  recommended: number;
  not_applicable: number;
}
export interface MigrationScenario {
  id: MigrationScenarioId;
  description: string;
  counts: MigrationCounts;
  blocking: number;
  modules: Record<string, MigrationCounts>;
}
export interface MigrationScenarioRule {
  id: string;
  module: string;
  field: string | null;
  message: string | null;
  s4_area: string | null;
  s4_impact: string | null;
  impact_note: string | null;
  relevance: MigrationRelevance;
  rationale: string;
}
export interface MigrationScenarios {
  scenarios: MigrationScenario[];
  rules: MigrationScenarioRule[] | null;
}

/** The four scenarios with counts; with a scenario, also its rules (optionally of one relevance). */
export const getMigrationScenarios = (scenario?: MigrationScenarioId, relevance?: MigrationRelevance): Promise<MigrationScenarios> =>
  v2Get<MigrationScenarios>("/rules/migration-scenarios", { scenario, relevance });

/** GET /rules/summary: rule counts by category, severity, switched-on state and source. */
export const getRulesSummary = (): Promise<{ summary: RulesSummaryItem[] }> => v2Get("/rules/summary");
/** GET /rules/{id}: one rule with its definition. */
export const getRule = (id: string): Promise<Rule> => v2Get<Rule>(`/rules/${encodeURIComponent(id)}`);
/** POST /rules/dry-run: evaluates a steward-written rule over a run's stored extract. Writes nothing. */
export const dryRunCustomRule = (body: CustomRuleDraft): Promise<DryRunResult> => v2Send<DryRunResult>("POST", "/rules/dry-run", body);
/** POST /rules/custom: saves a steward-written rule for this tenant. Needs manage_rules. */
export const createCustomRule = (body: CustomRuleDraft): Promise<{ id: string; name: string }> => v2Send("POST", "/rules/custom", body);
