import { uploadApiClient } from "@/lib/api/client";
import { v2Get, v2Send } from "./client";
import { fixtureActive } from "./fixture";
import { fixtureExport } from "./fixtures";
import { saveBlob } from "./work";

/** One rule's finding (GET /findings). Only the fields the screen reads are typed. */
export interface FindingRow {
  id: string;
  version_id: string;
  module: string;
  check_id: string;
  severity: "critical" | "high" | "medium" | "low";
  dimension: string | null;
  affected_count: number;
  total_count: number | null;
  pass_rate: number | null;
  remediation_text: string | null;
  business_name: string | null;
  /** The rule revision and the stored data (snapshot) the finding was judged on; null before they were tracked. */
  rule_revision?: number | null;
  snapshot_id?: string | null;
  /** True when the rule is advisory: shown for review, not counted in the score. */
  advisory?: boolean;
}
export interface FindingsPage { findings: FindingRow[]; total: number }
export interface FindingsQuery { module?: string; severity?: string; limit?: number; /** Advisory rules are left out unless asked for. */ advisory?: "only" | "include" }

/** Failing rules only, worst first: a rule that passes is not a finding to work. */
export const getFindings = (q: FindingsQuery = {}): Promise<FindingsPage> =>
  v2Get<FindingsPage>("/findings", { failing: true, sort: "severity", limit: 200, ...q });

/** GET /findings/aggregate: failing-rule totals by severity, the figures a run's score counts. */
export interface FindingsAggregate {
  total: number;
  affected_records: number;
  severity: { critical: number; high: number; medium: number; low: number };
}
export const getFindingsAggregate = (q: Pick<FindingsQuery, "module" | "severity"> = {}): Promise<FindingsAggregate> =>
  v2Get<FindingsAggregate>("/findings/aggregate", q);

/** GET /findings/export under the filters on screen, saved as a file. */
export async function exportFindings(q: Pick<FindingsQuery, "module" | "severity">, format: "csv" | "xlsx"): Promise<{ filename: string }> {
  const fallback = `findings.${format}`;
  if (fixtureActive()) {
    const { filename, blob } = fixtureExport({ ...q, format } as Parameters<typeof fixtureExport>[0], fallback);
    saveBlob(blob, filename);
    return { filename };
  }
  const r = await uploadApiClient.get<Blob>("/api/v1/findings/export", { responseType: "blob", params: { failing: true, format, ...q } });
  const cd = (r.headers?.["content-disposition"] as string | undefined) ?? "";
  const filename = decodeURIComponent(/filename="?([^";]+)"?/i.exec(cd)?.[1] ?? fallback);
  saveBlob(r.data, filename);
  return { filename };
}

/** GET, POST and DELETE /saved-views: the person's named filter sets for one page. */
export interface FindingsView { id: string; name: string; filters: Record<string, string>; created_at: string | null }
export const getSavedViews = (route: string): Promise<{ views: FindingsView[] }> => v2Get("/saved-views", { route });
export const postSavedView = (route: string, name: string, filters: Record<string, string>): Promise<FindingsView> =>
  v2Send<FindingsView>("POST", "/saved-views", { route, name, filters });
export const deleteSavedView = (id: string): Promise<void> => v2Send<void>("DELETE", `/saved-views/${encodeURIComponent(id)}`);

/** GET /work/search: a failing record by key or name, across objects. */
export interface WorkHit { module: string; version_id: string; record_key: string; name: string | null; issues: number; status: string; severity: string }
export const searchWork = (q: string): Promise<{ items: WorkHit[] }> => v2Get("/work/search", { q });

/** GET /runs/{id}/cause-clusters: rules whose failing records overlap, with the value most of them share. */
export interface Basis { text: string; basis: string }
export interface CauseCluster {
  size: number;
  rule_ids: string[];
  shared_records: number;
  jaccard: number;
  shared_cause: Basis | null;
  suggested_fix: Basis | null;
  sample_record_keys: string[];
}
export interface CauseClusters { version_id: string; records_read: number; truncated: boolean; clusters: CauseCluster[] }
export const getRunCauseClusters = (runId: string, threshold = 0.8): Promise<CauseClusters> =>
  v2Get<CauseClusters>(`/runs/${encodeURIComponent(runId)}/cause-clusters`, { threshold });

/** GET /findings/intel (api/services/finding_intel.py): what the finding card says beyond the finding. Every part is read
 * from what Meridian stored, or is `unknown` with a reason code; nothing is guessed. */
export interface IntelOrigin { origin?: string | null; tcode?: string | null; share?: number | null; share_low?: number | null; share_high?: number | null; analysed: number; total: number }
export interface IntelRootCause {
  kind: "config" | "data" | "data_and_config" | "origin" | "structural" | "unknown";
  confidence?: string | null;
  basis?: string | null;
  detail: Record<string, unknown>;
  origin?: IntelOrigin | null;
  /** Records changed in SAP after a decision on them (open source-edit reviews). */
  source_edits: number;
  unknown_reason?: string | null;
}
export interface IntelFeature { feature?: string | null; system?: string | null; impact?: string | null; l1?: string | null; transactions: string[] }
export interface IntelScore { before?: number | null; after?: number | null; delta?: number | null; breaches_cleared: string[]; verdict_before?: string | null; verdict_after?: string | null; gates_opened: number }
export interface IntelImpact { features: IntelFeature[]; score?: IntelScore | null; downstream: string[]; blocks_load: boolean; unknown_reason?: string | null }
export interface IntelGroup { predictor: string; words?: string | null; target_table?: string | null; target_field?: string | null; records: number; severity?: string | null; message?: { class?: string; number?: string; text?: string | null; support?: number } | null; learned_from_log: boolean; precision?: number | null }
export interface IntelPrediction { state: "will_fail" | "no_failure_predicted" | "no_shadow_load" | "unreadable"; run_id?: string | null; records?: number | null; of?: number | null; groups: IntelGroup[] }
export interface IntelFix {
  status?: "pending" | "approved" | "rejected" | "engine" | "derivable" | "not_drafted" | "none" | null;
  source?: string | null;
  kind?: string | null;
  basis?: { kind: string; object?: string | null; target?: string | null } | null;
  steps: Record<string, unknown>[];
  verification?: { failing: number; fixed: number; broken: number; still_failing?: number; rejected?: number; touched_passing?: number } | null;
  confidence?: string | null;
  instruction?: string | null;
  workflow_status?: string | null;
  reason?: string | null;
}
export interface FindingIntel { version_id: string; check_id: string; module: string; finding_type: string; root_cause: IntelRootCause; impact: IntelImpact; prediction: IntelPrediction; fix: IntelFix }
export const getFindingIntel = (versionId: string, checkId: string): Promise<FindingIntel> =>
  v2Get<FindingIntel>("/findings/intel", { version_id: versionId, check_id: checkId });
