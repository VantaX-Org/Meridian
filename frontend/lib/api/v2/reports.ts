/**
 * Reports and their schedules, and the migration waves, on the endpoints the current interface uses
 * (api/routes/report_library.py, api/routes/reports.py, api/routes/migration.py).
 */
import type { CatalogueEntry, ReportFilePage, ReportSchedule, ReportScheduleInput, ScheduleOptions } from "@/lib/api/reports";
import type { MigrationWave, WaveCockpit, WaveStage } from "@/types/api";
import { v2Get, v2Send } from "./client";
import { v2Download } from "./download";

const enc = encodeURIComponent;

export type { CatalogueEntry, ReportFilePage, ReportSchedule, ReportScheduleInput, ScheduleOptions, MigrationWave };

/** GET /reports/catalogue: every report kind with the address that builds it for the run and object chosen. */
export const getCatalogue = (q: { version_id?: string; module?: string; compare?: string; record?: string } = {}): Promise<CatalogueEntry[]> => v2Get("/reports/catalogue", q);
export const getReportHistory = (q: { kind?: string; limit?: number; offset?: number } = {}): Promise<ReportFilePage> => v2Get("/reports/history", q);

/** Why a stored file cannot be rebuilt (409 not_rebuildable), or a given replay cannot be used (409 replay_not_usable). */
export type RebuildRefusal = { detail: "not_rebuildable" | "replay_not_usable"; reason: string };
/** What the check found: `match` is byte for byte, `inputs_changed` names the data that moved, `mismatch` is a defect. */
export type RebuildStatus = "match" | "inputs_changed" | "mismatch" | "failed";
export interface RebuildOut {
  id: string;
  file_id: string;
  replay_id: string | null;
  status: RebuildStatus;
  original_sha256: string | null;
  sha256: string | null;
  inputs_changed: string[];
  findings_match: boolean | null;
  guarantee: { byte_exact: boolean; reasons: string[] };
  error: string | null;
  duration_s: number | null;
  requested_by_label: string | null;
  created_at: string;
}
/** POST /reports/history/{id}/rebuild (needs export and view_audit): builds the file again and compares it with the stored one. */
export const rebuildReportFile = (id: string, body: { replay_id?: string } = {}): Promise<RebuildOut> => v2Send("POST", `/reports/history/${enc(id)}/rebuild`, body);
/** GET /reports/history/{id}/rebuilds: earlier rebuilds, newest first, at most 20. */
export const getReportRebuilds = (id: string): Promise<{ items: RebuildOut[] }> => v2Get(`/reports/history/${enc(id)}/rebuilds`);
/** The refusal a 409 carries, or null when the error is something else. */
export function rebuildRefusal(err: unknown): RebuildRefusal | null {
  const r = (err as { response?: { status?: number; data?: { detail?: unknown; reason?: unknown } } } | null)?.response;
  const d = r?.data;
  if (r?.status !== 409 || !d || (d.detail !== "not_rebuildable" && d.detail !== "replay_not_usable")) return null;
  return { detail: d.detail, reason: typeof d.reason === "string" ? d.reason : "" };
}

export const deleteReportFile = (id: string): Promise<void> => v2Send("DELETE", `/reports/history/${enc(id)}`);
export const downloadReportFile = (id: string, name: string): Promise<string> => v2Download(`/reports/history/${enc(id)}/download`, undefined, name);

/** Builds a report from its catalogue address (`/api/v1/...`) and saves it; the API records it in the history. */
export function buildReport(entry: CatalogueEntry): Promise<string> {
  if (!entry.url) throw new Error("This report needs a run before it can be built.");
  const [path, query] = entry.url.replace(/^\/api\/v1/, "").split("?");
  const params = Object.fromEntries(new URLSearchParams(query ?? "").entries());
  const ext = entry.format.toLowerCase();
  return v2Download(path, params, `${entry.id}.${ext}`);
}

export const getSchedules = (): Promise<ReportSchedule[]> => v2Get("/reports/schedules");
export const getScheduleOptions = (): Promise<ScheduleOptions> => v2Get("/reports/schedules/options");
export const createSchedule = (body: ReportScheduleInput): Promise<ReportSchedule> => v2Send("POST", "/reports/schedules", body);
export const updateSchedule = (id: string, body: ReportScheduleInput): Promise<ReportSchedule> => v2Send("PUT", `/reports/schedules/${enc(id)}`, body);
export const deleteSchedule = (id: string): Promise<void> => v2Send("DELETE", `/reports/schedules/${enc(id)}`);
export const runScheduleNow = (id: string): Promise<{ queued: boolean; due_at: string }> => v2Send("POST", `/reports/schedules/${enc(id)}/run`);

/* ── Export centre (api/services/export_centre.py) ── */

export type ExportFormat = "xlsx" | "csv" | "json" | "pdf";
export type ExportSplit = "none" | "module" | "severity" | "run";
export type ExportSeverity = "critical" | "high" | "medium" | "low";
export type ExportRun = "latest" | "all";
export interface ExportDataset {
  id: string;
  name: string;
  /** Which of system, module, run and severity narrow this dataset. */
  filters: string[];
  /** A PDF exists (it delegates to the matching report). */
  pdf: boolean;
  columns: { key: string; header: string }[];
}
export interface ExportOptions {
  datasets: ExportDataset[];
  formats: ExportFormat[];
  splits: ExportSplit[];
  severities: ExportSeverity[];
}
export interface ExportRequest {
  dataset: string;
  format: ExportFormat;
  columns: string[];
  system: string | null;
  module: string | null;
  run: ExportRun;
  severity: ExportSeverity[];
  split: ExportSplit;
}

/** GET /reports/exports/options: the datasets the export centre writes, their columns and filters. */
export const getExportOptions = (): Promise<ExportOptions> => v2Get("/reports/exports/options");
/** POST /reports/exports: queues one export (needs export). Progress arrives on the jobs stream as kind export. */
export const startExport = (body: ExportRequest): Promise<{ job_id: string }> => v2Send("POST", "/reports/exports", body);

/* ── Migration waves ── */

export interface WavePatch {
  name?: string;
  modules?: string[];
  target_date?: string | null;
  stage?: WaveStage;
  min_readiness?: number;
  min_dqs?: number | null;
}
export interface WaveCreate {
  name: string;
  modules: string[];
  target_date?: string | null;
  stage: WaveStage;
  min_readiness: number;
  source_system_id?: string | null;
  target_system_id?: string | null;
  target_release?: string;
}

export const getWaves = async (): Promise<MigrationWave[]> => (await v2Get<{ waves: MigrationWave[] }>("/migration/waves")).waves;
export const createWave = (body: WaveCreate): Promise<MigrationWave> => v2Send("POST", "/migration/waves", body);
export const updateWave = (id: string, body: WavePatch): Promise<MigrationWave> => v2Send("PATCH", `/migration/waves/${enc(id)}`, body);
export const deleteWave = (id: string): Promise<void> => v2Send("DELETE", `/migration/waves/${enc(id)}`);
/** POST /migration/waves/{id}/signoff: signs a wave off. Needs approve; the server refuses a wave whose verdict is not go (409). */
export const signOffWave = (id: string): Promise<MigrationWave> => v2Send("POST", `/migration/waves/${enc(id)}/signoff`);

/** POST /migration/waves/{id}/run: analyses the whole wave (every object in it). Needs analyse; 400 when the wave has no source system or no object. */
export const runWave = (id: string): Promise<{ run_id: string; task_id: string; status: string; modules: string[] }> => v2Send("POST", `/migration/waves/${enc(id)}/run`);

/** GET /migration/waves/{id}/cockpit: per-object verdict, the top blockers and the wave's one score threshold (null: none set). */
export type WaveCockpitRead = WaveCockpit & { threshold: number | null };
export const getWaveCockpit = (id: string): Promise<WaveCockpitRead> => v2Get(`/migration/waves/${enc(id)}/cockpit`);

/** GET /migration/waves/{id}/report.{xlsx|pdf}: the readiness report. Needs export. */
export type WaveReportFormat = "xlsx" | "pdf";
/** GET /reports/trend.pdf: the score over the last `runs` (2 to 52) finished runs of this run's lineage. */
export const downloadTrendReport = (versionId: string, runs = 12): Promise<string> => v2Download("/reports/trend.pdf", { version_id: versionId, runs }, `meridian_trend_${versionId}.pdf`);
/** GET /reports/rules.pdf: one object's rule catalogue. The API needs `module` (422 without it). */
export const downloadRulesReport = (module: string): Promise<string> => v2Download("/reports/rules.pdf", { module }, `meridian_rules_${module}.pdf`);
/** GET /reports/dictionary.pdf: the SAP tables and fields Meridian reads; `module` limits it to one object. */
export const downloadDictionaryReport = (module?: string): Promise<string> =>
  v2Download("/reports/dictionary.pdf", module ? { module } : undefined, `meridian_dictionary${module ? `_${module}` : ""}.pdf`);
export const downloadWaveReport = (id: string, fmt: WaveReportFormat): Promise<string> => v2Download(`/migration/waves/${enc(id)}/report.${fmt}`, undefined, `migration_readiness.${fmt}`);

/** POST /migration/waves/{id}/blockers/fix-batch: drafts a cleaning batch for the open issues on the records one blocker holds. Needs apply. */
export interface FixBatchDraft {
  id: string;
  status: string;
  items: number;
  with_proposal: number;
  auto_approvable: number;
}
export const draftBlockerFixBatch = (id: string, body: { module: string; gap_type?: string; field?: string | null; record_keys?: string[] }): Promise<FixBatchDraft> => v2Send("POST", `/migration/waves/${enc(id)}/blockers/fix-batch`, body);
