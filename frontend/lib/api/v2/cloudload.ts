/**
 * The load into an SAP Ariba or SAP Concur target (slice P4), api/routes/cloud_load.py:
 *   POST   /systems/{id}/target-rules                         (the rules from SAP's documented import and API layouts)
 *   POST   /migration/runs/{id}/cloud-load/template           (the collection template, one sheet per layout)
 *   POST   /migration/runs/{id}/cloud-load/template/read      (a filled template back as {layout: [row]})
 *   POST   /runs/{id}/load/{ariba|concur}/dry-run            (dry run: the rules, Ariba's import order, Concur's route check)
 *   POST   /migration/runs/{id}/cloud-load/files              (Ariba's import CSVs in order, or Concur's 305/350 file)
 *   POST   /runs/{id}/load/{ariba|concur}/load               (queues the API load behind every server guard and four eyes)
 *   GET    /runs/{id}/load/{ariba|concur}/records            (per-record status)
 *   POST   /runs/{id}/load/{ariba|concur}/reconcile          (read the approved records back)
 */
import { uploadApiClient } from "@/lib/api/client";
import { v2Send } from "./client";
import { getLoadRecords, loadAndWait, loadDryRun, loadReconcile, runDestination } from "./loads";
import { saveBlob, v2Download } from "./download";
import { fixtureActive } from "./fixture";
import { fixtureWrite } from "./fixtures";
import type { StagingReconcile } from "./migration";

export type CloudRecords = Record<string, Record<string, unknown>[]>;
export interface CloudFinding { rule: string; severity: string; message: string; family?: string; message_key?: string | null; message_params?: Record<string, string> | null; message_texts?: string[] | null; }
export interface CloudStep { step: number; object: string; file: string; rows: number; why: string }
export interface CloudDryRun {
  system_type: string;
  sets: Record<string, { records?: number; label?: string; error?: string; errors?: number; warnings?: number; unknown_columns?: string[] }>;
  records: Record<string, Record<string, CloudFinding[]>>;
  ok: boolean; records_sha256: string; order: CloudStep[]; warnings: string[]; route_conflicts: string[];
}
export interface CloudRecordResult { set: string; key: string; op: string | null; status: string; http_code: number | null; message: string; target_key: string | null }
export interface CloudLoadOut { status: string; reason?: string; sets?: Record<string, Record<string, number>>; records: CloudRecordResult[]; records_truncated: boolean; dry_run?: CloudDryRun; job_id?: string }
export interface CloudStoredRecord { object: string; record_key: string; operation: string | null; status: string; http_code: number | null; message: string | null; target_key: string | null; provision_id: string | null; updated_at: string | null }
export interface CloudCell { sheet: string; row: number; field: string; reason: string }
export interface CloudTemplateRead { records: CloudRecords; refused: CloudCell[]; skipped: Record<string, string>; ignored: Record<string, string[]>; records_sha256: string }
export interface CloudTargetRules { summary: Record<string, unknown>; gaps: string[]; metadata_hash?: string | null; generated_at?: string | null }

const run = (id: string) => `/migration/runs/${encodeURIComponent(id)}/cloud-load`;

export const generateCloudRules = (systemId: string) => v2Send<CloudTargetRules>("POST", `/systems/${encodeURIComponent(systemId)}/target-rules`, {});
export const downloadCloudTemplate = (id: string, kind: string) => v2Download(`${run(id)}/template`, undefined, `${kind}_collection_${id}.xlsx`, "post", new FormData());
export async function readCloudTemplate(id: string, file: File): Promise<CloudTemplateRead> {
  if (fixtureActive()) return fixtureWrite<CloudTemplateRead>("POST", `${run(id)}/template/read`, { filled: file }, {});
  const form = new FormData();
  form.append("filled", file);
  const { data } = await uploadApiClient.post<CloudTemplateRead>(`/api/v1${run(id)}/template/read`, form, { headers: { "Content-Type": "multipart/form-data" } });
  return data;
}
export const cloudDryRun = async (id: string, records: CloudRecords) => loadDryRun<CloudDryRun>(id, await runDestination(id), records);
/** The import files: a JSON body (the records), so not v2Download's form. Returns the name saved. */
export async function downloadCloudFiles(id: string, records: CloudRecords, entityCode?: string): Promise<string> {
  if (fixtureActive()) return v2Download(`${run(id)}/files`, undefined, `import_files_${id}`, "post");
  try {
    const res = await uploadApiClient.post<Blob>(`/api/v1${run(id)}/files`, { records, entity_code: entityCode || undefined }, { responseType: "blob" });
    const name = /filename="?([^";]+)"?/i.exec(String(res.headers?.["content-disposition"] ?? ""))?.[1] ?? `import_files_${id}`;
    saveBlob(res.data, name);
    return name;
  } catch (err: unknown) {
    const data = (err as { response?: { data?: unknown } }).response?.data;
    const detail = data instanceof Blob ? await data.text().then((x) => (JSON.parse(x) as { detail?: string }).detail).catch(() => undefined) : undefined;
    throw detail ? new Error(detail) : err;
  }
}
/** Queues the load and waits for the worker: the answer is the load's result, as before, with its job id. */
export const cloudLoad = async (id: string, records: CloudRecords) => loadAndWait<CloudLoadOut>(id, await runDestination(id), { records });
export async function getCloudLoadRecords(id: string): Promise<{ counts: Record<string, number>; records: CloudStoredRecord[] }> {
  const got = await getLoadRecords(id, await runDestination(id));
  return { counts: got.counts, records: got.records.map((r) => ({ object: r.object, record_key: r.record_key, operation: r.operation, status: r.status, http_code: r.http_code, message: r.message, target_key: r.target_key, provision_id: r.provision_id, updated_at: r.updated_at })) };
}
/** The records are a cross-check only: the server compares the approved records of the last load. */
export const cloudReconcile = async (id: string, records: CloudRecords) => loadReconcile<StagingReconcile>(id, await runDestination(id), records);
