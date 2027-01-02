/**
 * The load into an S/4HANA Cloud target through its released OData APIs (slices P2.1 to P2.5):
 *   GET    /systems/{id}/service-documents                 (the stored $metadata per service, value lists read)
 *   PUT    /systems/{id}/service-documents/{service}       (register a service: scenario, path, $metadata)
 *   POST   /systems/{id}/service-documents/refresh         (queue a read of every service's $metadata, GET only)
 *   POST   /systems/{id}/service-documents/value-lists     (queue a read of the value lists the rules need, GET only)
 *   POST   /systems/{id}/target-rules                      (generate the target rules from the documents)
 *   POST   /migration/runs/{id}/s4-load/template           (the collection template, one sheet per loadable set)
 *   POST   /migration/runs/{id}/s4-load/template/read      (a filled template back as {set: [payload]})
 * and, through the load contract's route family (./loads.ts), with the destination s4hana_cloud or btp:
 *   POST   /runs/{id}/load/{destination}/dry-run           (dry run: the target rules on the records, nothing sent)
 *   POST   /runs/{id}/load/{destination}/load              (queues the load behind every server guard and four eyes)
 *   GET    /runs/{id}/load/{destination}/records           (per-record status)
 *   POST   /runs/{id}/load/{destination}/reconcile         (read the approved records back by key)
 */
import { uploadApiClient } from "@/lib/api/client";
import { v2Get, v2Send } from "./client";
import { v2Download } from "./download";
import { fixtureActive } from "./fixture";
import { fixtureWrite } from "./fixtures";
import { getLoadRecords, loadAndWait, loadDryRun, loadReconcile, runDestination } from "./loads";
import type { StagingReconcile } from "./migration";

export type S4Records = Record<string, Record<string, unknown>[]>;

export interface ServiceDocument {
  service: string; scenario: string | null; service_path: string | null; metadata_hash: string | null; fetched_at: string | null;
  version: string | null; sets: number; loadable_sets: number; value_lists_read: number | null; value_list_errors: Record<string, string>;
}
export interface Queued { task_id: string; status: string }
export interface S4TargetRules { summary: Record<string, unknown>; gaps: string[]; metadata_hash?: string | null; generated_at?: string | null }
export interface S4Finding { rule: string; severity: string; message: string; message_key?: string | null; message_params?: Record<string, string> | null; message_texts?: string[] | null; }
export interface S4DryRun {
  sets: Record<string, { records: number; service?: string; error?: string; errors?: number; warnings?: number; unknown_properties?: string[]; duplicate_keys?: number }>;
  records: Record<string, Record<string, S4Finding[]>>;
  ok: boolean; records_sha256: string;
}
export interface S4RecordResult { set: string; key: string; op: string | null; status: string; http_code: number | null; message: string; target_key: string | null }
export interface S4LoadOut { status: string; reason?: string; sets?: Record<string, Record<string, number>>; records: S4RecordResult[]; records_truncated: boolean; dry_run?: S4DryRun; job_id?: string }
export interface S4StoredRecord { entity_set: string; record_key: string; operation: string | null; status: string; http_code: number | null; message: string | null; target_key: string | null; updated_at: string | null }
export interface S4Cell { sheet: string; row: number; field: string; reason: string }
export interface S4TemplateRead {
  records: S4Records; sets: Record<string, { sheet: string; rows: number; cells: number }>; refused: S4Cell[];
  skipped: Record<string, string>; ignored: Record<string, string[]>; records_sha256: string;
}

const sys = (id: string) => `/systems/${encodeURIComponent(id)}`;
const run = (id: string) => `/migration/runs/${encodeURIComponent(id)}/s4-load`;

export const getServiceDocuments = (systemId: string) => v2Get<ServiceDocument[]>(`${sys(systemId)}/service-documents`);
export const putServiceDocument = (systemId: string, service: string, body: { scenario?: string; service_path?: string; edmx?: string }) =>
  v2Send<ServiceDocument>("PUT", `${sys(systemId)}/service-documents/${encodeURIComponent(service)}`, body);
export const refreshServiceDocuments = (systemId: string) => v2Send<Queued>("POST", `${sys(systemId)}/service-documents/refresh`);
export const readValueLists = (systemId: string) => v2Send<Queued>("POST", `${sys(systemId)}/service-documents/value-lists`);
export const generateS4Rules = (systemId: string) => v2Send<S4TargetRules>("POST", `${sys(systemId)}/target-rules`, {});

export const downloadS4Template = (id: string, pack?: string) => {
  const form = new FormData();
  if (pack) form.append("pack", pack);
  return v2Download(`${run(id)}/template`, undefined, `s4_collection_${id}.xlsx`, "post", form);
};
export async function readS4Template(id: string, file: File): Promise<S4TemplateRead> {
  if (fixtureActive()) return fixtureWrite<S4TemplateRead>("POST", `${run(id)}/template/read`, { filled: file }, {});
  const form = new FormData();
  form.append("filled", file);
  const { data } = await uploadApiClient.post<S4TemplateRead>(`/api/v1${run(id)}/template/read`, form, { headers: { "Content-Type": "multipart/form-data" } });
  return data;
}
export const s4DryRun = async (id: string, records: S4Records) => loadDryRun<S4DryRun>(id, await runDestination(id), records);
/** Queues the load and waits for the worker: the answer is the load's result, as before, with its job id. */
export const s4Load = async (id: string, records: S4Records) => loadAndWait<S4LoadOut>(id, await runDestination(id), { records });
export async function getS4LoadRecords(id: string): Promise<{ counts: Record<string, number>; records: S4StoredRecord[] }> {
  const got = await getLoadRecords(id, await runDestination(id));
  return { counts: got.counts, records: got.records.map((r) => ({ entity_set: r.object, record_key: r.record_key, operation: r.operation, status: r.status, http_code: r.http_code, message: r.message, target_key: r.target_key, updated_at: r.updated_at })) };
}
/** The records are a cross-check only: the server compares the approved records of the last load. */
export const s4Reconcile = async (id: string, records: S4Records) => loadReconcile<StagingReconcile>(id, await runDestination(id), records);
