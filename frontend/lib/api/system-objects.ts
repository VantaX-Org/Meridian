import apiClient from "./client";
import type { PreviewSource } from "@/types/api";

export type ScopeKey = "company_codes" | "plants" | "sales_orgs" | "purchasing_orgs";

export interface DownloadScope {
  company_codes?: string[];
  plants?: string[];
  sales_orgs?: string[];
  purchasing_orgs?: string[];
  /** YYYY-MM-DD — replaces the default window of transactional tables. */
  date_from?: string;
  date_to?: string;
  /** Skip rows already flagged for deletion in plant/org-level child tables. */
  exclude_deleted?: boolean;
}

export interface SystemObject {
  object: string;
  tables: string[];
  config_tables: string[];
  scope_filters: ScopeKey[];
  date_window: string[];
  last_download: { version_id: string; at: string; status: string; records: number | null } | null;
  /** Registry sources of this object whose names are not yet verified against SAP; empty when all are. */
  preview_sources?: PreviewSource[];
  /** False when the licence does not cover this object; setup shows it but will not schedule it. */
  licensed?: boolean;
}

export interface SystemVersion {
  id: string;
  run_at: string;
  label: string | null;
  status: string;
  objects: string[];
  scope: DownloadScope;
  records: Record<string, number>;
  analysed_at: string | null;
  rule_set: string | null;
  baseline: boolean;
  analysable: boolean;
  dqs: Record<string, number | null>;
  /** Rules generated from the system's field-status customizing, per segment. */
  field_status: { segment: string; definition: string | null; reason: string | null; rules: number }[];
  extraction_complete: boolean | null;
  coverage: {
    read: number;
    issues: { table: string; status: string; rows: number | null; source_rows: number | null; detail: string | null; truncated?: boolean }[];
  };
  outliers: Record<string, { label: string; outliers: number; checked: number }>;
}

/**
 * The system page's "Objects loaded" stat. Extracted objects (connectivity modules with rows) when there are any;
 * else the objects the system's latest run read, with its records, since a run tagged with the system holds that
 * system's data however it arrived. It used to say "—, Runs come from uploads" beside a run of 7 records and its
 * findings.
 */
export function objectsLoaded(
  modules: readonly { enabled: boolean; row_count: number }[],
  latest: Pick<SystemVersion, "objects" | "records"> | undefined,
): { value: string; hint: string | undefined } {
  const loaded = modules.filter((m) => m.enabled && m.row_count > 0).length;
  if (loaded > 0) return { value: `${loaded} of ${modules.length}`, hint: undefined };
  const objects = latest?.objects ?? [];
  if (objects.length) {
    const records = Object.values(latest?.records ?? {}).reduce((a, n) => a + (n ?? 0), 0);
    return {
      value: objects.length.toLocaleString(),
      hint: `${records.toLocaleString()} ${records === 1 ? "record" : "records"} in the latest run`,
    };
  }
  return { value: "—", hint: modules.length ? `${modules.length} objects not extracted yet` : undefined };
}

export type TrendFlag ="scope_changed" | "rules_changed" | "volume_shift" | "incomplete_extract";

export interface TrendPoint {
  version_id: string;
  run_at: string;
  label: string | null;
  baseline: boolean;
  dqs: number | null;
  dqs_delta?: number;
  dimensions: Record<string, number | null>;
  records: number | null;
  failing_records: number;
  failing_records_delta?: number;
  failing_checks: number;
  issues_opened: number;
  issues_resolved: number;
  scope: DownloadScope;
  rule_set: string | null;
  comparable: boolean;
  flags: TrendFlag[];
  /** The extraction behind this point did not finish (metadata.extraction_complete === false). */
  incomplete?: boolean;
}

export interface TrendSummary {
  object: string;
  points: number;
  dqs: number | null;
  dqs_delta?: number;
  failing_records: number;
  failing_records_delta?: number;
  comparable: boolean;
  flags: TrendFlag[];
  vs_baseline: { version_id: string; pinned: boolean; dqs_delta: number; failing_records_delta: number } | null;
}

const base = (id: string) => `/api/v1/systems/${id}`;

export async function getSystemObjects(id: string): Promise<{ system_type: string; objects: SystemObject[] }> {
  return (await apiClient.get(`${base(id)}/objects`)).data;
}

/** The job id is `dl-<version_id>`, so the run this download created is known immediately. */
export function runIdOfDownload(jobId: string): string {
  return jobId.replace(/^dl-/, "");
}

export async function startDownload(
  id: string,
  body: { objects: string[]; scope: DownloadScope; label?: string; analyse: boolean; /** Target system and per-object templates; each template is auto-filled once the run is stored. */ target_system_id?: string; target_template_ids?: Record<string, string>; /** Re-read only what changed since the last download of the same objects and scope. */ delta?: boolean }
): Promise<{ job_id: string; status: string }> {
  return (await apiClient.post(`${base(id)}/downloads`, body)).data;
}

/** The download in flight for a system (or one that just finished or failed). */
export interface DownloadProgress {
  status: "queued" | "running" | "complete" | "failed";
  job_id: string;
  label: string | null;
  objects: string[];
  started_at: string;
  step?: "connecting" | "reading" | "saving";
  table?: string;
  tables_done?: number;
  tables_total?: number;
  rows_read?: number;
  table_rows?: number | null;
  percent?: number;
  error?: string;
  version_id?: string;
}

/**
 * Poll interval for `getSystemVersions`: poll while a download is queued or running. Just after a download is
 * started (`awaitedJobId`, the `job_id` `startDownload` returned) the worker has not published progress yet and a
 * stale finished one may still be cached, so keep polling until that job reports a terminal status. Jobs are matched
 * by id, never by timestamp, so client and server clocks do not matter.
 */
export function downloadPollMs(download: DownloadProgress | null | undefined, awaitedJobId: string | null): number | false {
  const status = download?.status;
  if (status === "queued" || status === "running") return 4000;
  return awaitedJobId !== null && download?.job_id !== awaitedJobId ? 4000 : false;
}

export async function getSystemVersions(
  id: string
): Promise<{ versions: SystemVersion[]; download: DownloadProgress | null }> {
  return (await apiClient.get(`${base(id)}/versions`)).data;
}

export async function getTrends(
  id: string,
  object?: string,
  allSeries = false
): Promise<{ summary: TrendSummary[]; series: Record<string, TrendPoint[]> }> {
  return (await apiClient.get(`${base(id)}/trends`, { params: { object, all_series: allSeries || undefined } })).data;
}

export async function analyseVersion(versionId: string): Promise<{ status: string }> {
  return (await apiClient.post(`/api/v1/versions/${versionId}/analyse`)).data;
}

export interface ReferenceCountry {
  country: string;
  records: number;
  loaded_at: string | null;
}

export interface ReferenceList {
  kind: string;
  records: number;
  countries: string[];
  /** When the list last changed. */
  loaded_at?: string | null;
  /** Rows and load time per country; a postal code upload replaces only the countries it contains. */
  by_country?: ReferenceCountry[];
}

export async function getReferenceLists(id: string): Promise<ReferenceList[]> {
  return (await apiClient.get(`${base(id)}/reference`)).data;
}

/** CSV with columns country,postcode[,city[,region]] (SAP country key). Replaces the rows of the countries it contains. */
export async function uploadPostalCodes(id: string, csv: File): Promise<ReferenceList> {
  return (
    await apiClient.post(`${base(id)}/reference/postal-codes`, await csv.text(), {
      headers: { "Content-Type": "text/csv" },
    })
  ).data;
}

/** The licensed SWIFT BIC directory as CSV (first column: BIC). Replaces the system's current directory. */
export async function uploadBicDirectory(id: string, csv: File): Promise<ReferenceList> {
  return (
    await apiClient.post(`${base(id)}/reference/bic`, await csv.text(), {
      headers: { "Content-Type": "text/csv" },
    })
  ).data;
}
