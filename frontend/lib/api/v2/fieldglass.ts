/**
 * The load into an SAP Fieldglass target through its upload connectors (phase P4; api/routes/fieldglass_load.py):
 *   GET    /systems/{id}/fieldglass/connectors                (the connectors Meridian loads, with the tenant's settings)
 *   PUT    /systems/{id}/fieldglass/connectors/{object}       (one connector's settings and downloaded template)
 *   POST   /systems/{id}/fieldglass/target-rules              (generate the target rules from the connectors)
 *   POST   /migration/runs/{id}/fieldglass/file               (one connector's upload file, or its blank template)
 *   POST   /migration/runs/{id}/fieldglass/file/read          (a filled upload file back as records)
 *   POST   /migration/runs/{id}/fieldglass/dry-run            (the target rules on the records, nothing sent)
 *   POST   /migration/runs/{id}/fieldglass/upload             (the upload, behind every server guard and four eyes)
 *   GET    /migration/runs/{id}/fieldglass/uploads            (the files sent and their status)
 *   POST   /migration/runs/{id}/fieldglass/reconcile          (read back through the download connectors)
 */
import { uploadApiClient } from "@/lib/api/client";
import { v2Get, v2Send } from "./client";
import { v2Download } from "./download";
import { fixtureActive } from "./fixture";
import { fixtureWrite } from "./fixtures";
import type { StagingReconcile } from "./migration";

export type FgRecords = Record<string, Record<string, unknown>[]>;
export type FgVersion = "API-V1.0" | "API-A-V1.0" | "BULK-DELTA-V1.0" | "BULK-FULL-V1.0";

export interface FgConnector {
  object: string; name: string; section: string; pages: string; versions: string[]; predecessors: string[]; unique: string;
  connector: string | null; download: string | null; download_standard: string; version: string | null; template: boolean;
  columns: { name: string; type?: string | null; required?: unknown }[]; custom: string[]; extra: string[]; missing: string[];
  refusal?: string | null;
}
export interface FgCatalogue { connectors: FgConnector[]; gaps: string[]; catalogue_hash: string }
export interface FgRules { rules: number; by_family: Record<string, number>; gaps: string[]; metadata_hash: string }
export interface FgFinding { rule: string; severity: string; message: string }
export interface FgDryRun {
  sets: Record<string, { records: number; error?: string; errors?: number; warnings?: number; unknown_columns?: string[]; duplicate_keys?: number }>;
  records: Record<string, Record<string, FgFinding[]>>;
  ok: boolean; records_sha256: string; order: string[]; test_run: string; stale?: string;
}
export interface FgFileRead { object: string; records: FgRecords; unknown_columns: string[]; records_sha256: string }
export interface FgUpload { object: string; status: string; records: number; http_code?: number | null; message?: string | null; file_sha256?: string | null; uploaded_at?: string | null }
export interface FgUploadOut { status: string; reason?: string; uploads?: FgUpload[]; dry_run?: FgDryRun }

const sys = (id: string) => `/systems/${encodeURIComponent(id)}/fieldglass`;
const run = (id: string) => `/migration/runs/${encodeURIComponent(id)}/fieldglass`;

export const getFgConnectors = (systemId: string) => v2Get<FgCatalogue>(`${sys(systemId)}/connectors`);
export const putFgConnector = (systemId: string, object: string, body: { connector_name?: string; download_name?: string; version?: FgVersion; template?: string }) =>
  v2Send<FgConnector>("PUT", `${sys(systemId)}/connectors/${encodeURIComponent(object)}`, body);
export const generateFgRules = (systemId: string) => v2Send<FgRules>("POST", `${sys(systemId)}/target-rules`, {});
export const downloadFgFile = (id: string, object: string, rows: Record<string, unknown>[] = []) =>
  v2Download(`${run(id)}/file`, undefined, `fieldglass_${object}_${id}.csv`, "post", { object, rows });
export async function readFgFile(id: string, file: File): Promise<FgFileRead> {
  if (fixtureActive()) return fixtureWrite<FgFileRead>("POST", `${run(id)}/file/read`, { filled: file }, {});
  const form = new FormData();
  form.append("filled", file);
  const { data } = await uploadApiClient.post<FgFileRead>(`/api/v1${run(id)}/file/read`, form, { headers: { "Content-Type": "multipart/form-data" } });
  return data;
}
export const fgDryRun = (id: string, records: FgRecords) => v2Send<FgDryRun>("POST", `${run(id)}/dry-run`, { records });
export const fgUpload = (id: string, records: FgRecords) => v2Send<FgUploadOut>("POST", `${run(id)}/upload`, { records });
export const getFgUploads = (id: string) => v2Get<{ uploads: FgUpload[] }>(`${run(id)}/uploads`);
export const fgReconcile = (id: string, records: FgRecords) => v2Send<StagingReconcile>("POST", `${run(id)}/reconcile`, { records });
