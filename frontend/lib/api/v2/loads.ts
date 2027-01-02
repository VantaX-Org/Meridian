/**
 * The load contract's one route family (api/routes/loads.py), for every destination:
 *   GET    /runs/{id}/load                                  (the run's destination and the ten stages of each)
 *   POST   /runs/{id}/load/{destination}/dry-run            (the target rules on the records; keeps them for approval)
 *   POST   /runs/{id}/load/{destination}/load               (queues the load of the approved records: a job)
 *   GET    /runs/{id}/load/{destination}/jobs/{job}         (the job: queued, running, then its result)
 *   GET    /runs/{id}/load/{destination}/records            (the per-record ledger; files for Fieldglass)
 *   POST   /runs/{id}/load/{destination}/reconcile          (read the approved records back and compare)
 *   GET    /runs/{id}/load/{destination}/reconciliations    (every reconcile of the destination, newest first)
 * The load runs in the worker; loadAndWait polls its job and answers the load's result as the old routes did.
 */
import { v2Get, v2Send } from "./client";

export type LoadDestination =
  | "successfactors" | "staging" | "bapi" | "ewm_file" | "s4hana_cloud" | "btp" | "ariba" | "concur" | "fieldglass";
export type LoadRecords = Record<string, Record<string, unknown>[]>;

export interface LoadStage { status: "implemented" | "delegated" | "not_applicable"; ref?: string | null; note?: string | null; reason?: string | null }
export interface LoadContract {
  run_id: string; system_type: string | null; destination: LoadDestination | null;
  destinations: { name: LoadDestination; label: string; system_types: string[]; ledger: string; stages: Record<string, LoadStage> }[];
}
export interface LoadJob {
  job_id: string; run_id: string; destination: LoadDestination; status: string; records_sha256?: string | null;
  result?: Record<string, unknown> | null; error?: string | null; error_status?: number | null;
}
export interface LoadRecord {
  destination: string; object: string; record_key: string; operation: string | null; status: string; http_code: number | null;
  message: string | null; target_key: string | null; provision_id: string | null; payload_sha256: string | null; file_sha256: string | null; updated_at: string | null;
}
export interface LoadFile { object: string; status: string; records: number; http_code?: number | null; message?: string | null; file_sha256?: string | null; uploaded_at?: string | null }
export interface LoadRecordsOut { counts: Record<string, number>; records: LoadRecord[]; files?: LoadFile[] | null }

const RUNNING = new Set(["queued", "running"]);
const base = (id: string, dest: LoadDestination) => `/runs/${encodeURIComponent(id)}/load/${dest}`;

export const getLoadContract = (id: string) => v2Get<LoadContract>(`/runs/${encodeURIComponent(id)}/load`);

/** The destination the run's records load into (its target's system type, looked up in the registry). */
export async function runDestination(id: string): Promise<LoadDestination> {
  const c = await getLoadContract(id);
  if (!c.destination) throw Object.assign(new Error("The run's target takes no load here."), { response: { status: 422, data: { detail: "The run's target takes no load here." } } });
  return c.destination;
}

export const loadDryRun = <T>(id: string, dest: LoadDestination, records: LoadRecords) =>
  v2Send<T>("POST", `${base(id, dest)}/dry-run`, { records });
export const getLoadJob = (id: string, dest: LoadDestination, job: string) => v2Get<LoadJob>(`${base(id, dest)}/jobs/${encodeURIComponent(job)}`);
export const getLoadRecords = (id: string, dest: LoadDestination) => v2Get<LoadRecordsOut>(`${base(id, dest)}/records`);
export const loadReconcile = <T>(id: string, dest: LoadDestination, records?: LoadRecords) =>
  v2Send<T>("POST", `${base(id, dest)}/reconcile`, { records: records ?? null });

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

/**
 * Queue the load and wait for its job. The records go in the body, or (the staging load, whose dry run kept the rows
 * or the workbook) the approved payload's `records_sha256`. Resolves with the load's result and its job id; a refusal or failure in the
 * worker rejects like a refused request, with the API's sentence as `response.data.detail`.
 */
export async function loadAndWait<T extends object>(id: string, dest: LoadDestination,
  body: ({ records: LoadRecords } | { records_sha256: string }) & Record<string, unknown>,
  every = 1000): Promise<T & { job_id?: string }> {
  let job = await v2Send<LoadJob>("POST", `${base(id, dest)}/load`, body);
  if (job.status === "skipped" && !job.job_id) return { status: "skipped", reason: "sandbox" } as unknown as T;
  while (RUNNING.has(job.status)) {
    await wait(every);
    job = await getLoadJob(id, dest, job.job_id);
  }
  if (job.status === "refused" || job.status === "failed") {
    const detail = job.error ?? "The load failed.";
    throw Object.assign(new Error(detail), { response: { status: job.error_status ?? 500, data: { detail } } });
  }
  return { ...(job.result ?? { status: job.status }), job_id: job.job_id } as T & { job_id?: string };
}
