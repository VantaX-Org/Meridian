/** Reads behind the findings drawer, fixture-aware. Shapes: api/routes/findings.py and api/services/config_pairing.py. */
import type { FindingContext } from "@/lib/api/config-pairing";
import type { RuleApplicability } from "@/lib/api/config-load";
import type { FindingReportContext } from "@/types/api";
import { v2Get } from "./client";
import { v2Download } from "./download";

export type { FindingContext, RuleApplicability, FindingReportContext };

/** GET /config-pairing/finding-context: source and target keys of the config object the rule depends on.
 *  ponytail: one field only (v2Get sends no repeated keys); the rule's own condition finds the object without it. */
export const getFindingConfigContext = (p: { ruleId: string; module: string; versionId?: string; field?: string }) =>
  v2Get<FindingContext | null>("/config-pairing/finding-context", { rule_id: p.ruleId, module: p.module, version_id: p.versionId, fields: p.field });

/** GET /findings/rules/{check_id}/applicability: one row per active system. */
export const getRuleApplicabilityV2 = (checkId: string, module?: string) =>
  v2Get<RuleApplicability>(`/findings/rules/${encodeURIComponent(checkId)}/applicability`, { module });

/** GET /findings/{finding_id}/report-context: patterns, effort and fix order from the run's report. */
export const getReportContext = (findingId: string) =>
  v2Get<FindingReportContext>(`/findings/${encodeURIComponent(findingId)}/report-context`);

/** GET /versions/{id}/findings/{check_id}/records/export: every failing record of the check as CSV or Excel. Needs the export permission. */
export const exportFailingRecords = (versionId: string, checkId: string, format: "csv" | "xlsx") =>
  v2Download(`/versions/${encodeURIComponent(versionId)}/findings/${encodeURIComponent(checkId)}/records/export`, { format }, `finding_records_${checkId}.${format}`);
