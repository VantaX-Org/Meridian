/**
 * The rules and setup reads and actions of Direction D that had no screen: the rule coverage matrix, hit-rate
 * history, rule names, dictionary lookups, rule and designer exports, the role matrix, the owner digest send,
 * configuration discovery from records, the per-module alignment drill and the landscape configuration status.
 */
import { v2Get, v2Send } from "./client";
import { v2Download } from "./download";
import type { CoverageMatrix, DdicField, RuleHistoryBatchRun, RuleNames } from "@/lib/api/rules";
import type { LandscapeConfigStatus } from "@/lib/api/config-load";
import type { AlignmentFinding } from "@/lib/api/config-intelligence";

export type { CoverageMatrix, DdicField, RuleHistoryBatchRun, LandscapeConfigStatus };

/** GET /rules/coverage: rules per object and DAMA dimension for the tenant. */
export const getRuleCoverage = (params?: { system?: string; authority?: string; check_class?: string; enabled?: boolean }) => v2Get<CoverageMatrix>("/rules/coverage", params);

/** GET /rules/history: the hit rate of every rule of one object over the last runs, keyed by check id. */
export const getRuleHistory = (versionId: string, module: string, limitRuns = 8) =>
  v2Get<{ version_id: string; module: string; history: Record<string, RuleHistoryBatchRun[]> }>("/rules/history", { version_id: versionId, module, limit_runs: limitRuns });

/** GET /rules/names: the plain words of each check id (at most 500). */
export const getRuleNames = (checkIds: readonly string[]) => v2Get<RuleNames>("/rules/names", { check_ids: checkIds.join(",") });

/** GET /ddic/fields: standard ECC dictionary entries for TABLE.FIELD names (at most 100). */
export const getDdicFields = (fields: readonly string[]) => v2Get<{ fields: DdicField[] }>("/ddic/fields", { fields: fields.join(",") });

export type FileFormat = "csv" | "xlsx";
/** GET /rules/export: every rule matching the filters, as a file. */
export const exportRules = (format: FileFormat, params?: { module?: string; severity?: string; search?: string }) => v2Download("/rules/export", { format, ...params }, `rules.${format}`);
/** GET /rules/{id}/history/export: one rule's hit rate per run, as a file. */
export const exportRuleHistory = (ruleId: string, format: FileFormat) => v2Download(`/rules/${encodeURIComponent(ruleId)}/history/export`, { format }, `rule_history.${format}`);

/** Process designer exports: PowerPoint or Signavio JSON, of a model (optionally one version) or of the reference. */
export const exportDesigner = (kind: "pptx" | "signavio", modelId: string | "reference", version?: number) =>
  modelId === "reference"
    ? v2Download(`/process-designer/reference/export/${kind}`, undefined, `reference.${kind === "pptx" ? "pptx" : "json"}`)
    : v2Download(`/process-designer/models/${encodeURIComponent(modelId)}/export/${kind}`, { version }, `process-model.${kind === "pptx" ? "pptx" : "json"}`);

/** GET /auth/roles: every role with its permissions. */
export const getRoleMatrix = () => v2Get<Record<string, string[]>>("/auth/roles");

/** POST /owners/digests/send: writes and mails the weekly digest now, for one owner or every owner. Needs manage_rules. */
export const sendOwnerDigests = (owner?: string) => v2Send<{ sent: number; owner: string | null }>("POST", "/owners/digests/send", owner ? { owner } : {});

export interface ConfigDiscoverSummary {
  sap_version: string;
  total_config_elements: number;
  active_processes: number;
  partial_processes: number;
  inactive_processes: number;
  total_findings: number;
  critical_findings: number;
  aggregate_chs: number;
  estimated_total_impact_zar: number;
  currency?: string;
}
/** POST /config/discover: runs configuration discovery over uploaded records. Needs analyse. */
export const discoverFromRecords = (records: Record<string, unknown>[]) => v2Send<{ summary: ConfigDiscoverSummary }>("POST", "/config/discover", { records });

/** GET /config/alignment/{module}: the alignment findings of one module from the latest discovery. */
export const getModuleAlignment = (module: string) =>
  v2Get<{ run_id: string; module?: string; total: number; findings: AlignmentFinding[]; currency?: string }>(`/config/alignment/${encodeURIComponent(module)}`);

/** GET /connectivity/config-load: the configuration load status of every active system. */
export const getConfigLandscape = () => v2Get<LandscapeConfigStatus>("/connectivity/config-load");
