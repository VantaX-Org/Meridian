"use client";

/**
 * The "Move to new instance" client: plan the move of every licensed object with its full history, check it, load it
 * (dry run first), reconcile and send a cut-over delta. Typed wrappers over /api/v1/migration/move.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import apiClient, { uploadApiClient } from "@/lib/api/client";
import { t } from "@/lib/v2/i18n";
import { fixtureActive } from "@/lib/api/v2/fixture";

const BASE = "/api/v1/migration/move";

export type MoveMode = "cleansed" | "as_is";
export type MoveMethod = "upsert" | "config_create" | "bapi" | "file_load" | "archive_only" | "module_api";
export type Severity = "error" | "warning";

/** `reason`: why the step sits in its wave (the destination catalogue, a mapping pack edge, or the stage fallback). `route`: where a set the destination does not take on upsert goes instead. */
export interface MoveStep { module: string; entity: string; method: MoveMethod; rows: number; history_rows: number; purge_type: string | null; depends_on: string[]; reason?: string | null; route?: string | null }
export interface MoveWave { wave: number; label: string; steps: MoveStep[] }
export interface ConfigListCounts { present: number; create: number; conflict: number }
export interface MoveIssue { entity: string | null; field: string | null; records: string[]; severity: Severity; reason: string }
export interface DqsOverall { before: number; after: number; delta: number; capped_before?: boolean; capped_after?: boolean }
/** What cleansed mode fixes by itself before loading. Records still failing load with their current value. */
export interface CleansingSummary {
  cells_fixed_per_rule: Record<string, number>;
  records_still_failing: number;
  dqs?: { overall?: DqsOverall; modules?: { module: string; before: number; after: number; delta: number }[] };
}
export interface Unfixable { rule: string; field: string; record_key: string; current_value: string | null; reason: string }
export interface RunCleansing { summary?: CleansingSummary; unfixable?: Unfixable[]; passes?: number }
export type PlanStatus = "building" | "ready" | "failed";
/** A cell of a filled collection template the check refused or warned on: sheet, row as Excel numbers it, column. */
export interface TemplateCell { sheet: string; row: number; field: string; reason: string }
/** The check of a filled collection template (POST /plans/{id}/templates): counts and cell positions, never values. */
export interface TemplateCheck {
  verdict: "pass" | "warn" | "fail";
  rows: number;
  files?: number;
  refused_total: number;
  refused: TemplateCell[];
  warnings_total: number;
  warnings: TemplateCell[];
  notes: string[];
  skipped: Record<string, string>;
  id?: string;
  sha256?: string;
}
/** A template accepted into the plan: who sent it, when, its SHA-256 and its check counts. */
export interface TemplateUpload {
  id: string;
  file_name: string | null;
  sha256: string;
  uploaded_by: string | null;
  uploaded_at: string;
  report: { verdict?: string; rows?: number; refused_total?: number; warnings_total?: number; files?: number };
}
/** A cell where a template value met a different source value: the side the pack's merge policy kept. */
export interface TemplateConflict { entity: string; key: string; property: string; policy: string; kept: string; upload: string }
export interface TemplateMerge { inserted: number; filled: number; replaced: number; kept: number; conflicts: TemplateConflict[]; conflicts_total: number }
export interface MovePlan {
  id: string;
  source: string | null;
  target: string;
  modules: string[];
  mode: MoveMode;
  waves: MoveWave[];
  unplaced: ({ module?: string; entity?: string; reason?: string } | string)[];
  /** What the plan does beyond a plain load: full purges, security data moving (policy move_security). */
  warnings?: string[];
  status: PlanStatus;
  reason?: string;
  config?: Record<string, ConfigListCounts>;
  cleansing?: CleansingSummary;
  /** What the mapping pack and the accepted templates did (counts and names); absent for an identity move. */
  mapping?: { templates?: TemplateMerge };
  /** Read settings and column names of a profiled file or database source; `source` is then null. */
  source_profile?: { kind: string; file_name?: string | null; profiles: unknown[] };
  preflight?: { status: string | null; issues?: MoveIssue[]; step?: number; of?: number; wave?: number; entity?: string; rows?: number; issues_so_far?: number; errors_so_far?: number; at?: string };
}
export interface MoveStepRun { entity: string; sent: number; ok: number; failed: number; error_rate: number }
export interface MoveWaveRun { wave: number; status: string; steps: MoveStepRun[] }
export interface MoveRun {
  id: string;
  plan_id?: string;
  kind?: "load" | "delta";
  status: string;
  reason?: string | null;
  dry_run: boolean;
  waves: MoveWaveRun[];
  progress?: MoveStepRun[];
  checkpoint: unknown;
  started_at: string | null;
  finished_at: string | null;
  cleansing?: RunCleansing | null;
}
export interface ReconEntity {
  entity: string;
  source_rows: number;
  target_rows: number;
  missing_in_target: string[];
  extra_in_target: string[];
  field_diffs: Record<string, number>;
  sample: { key: string; field: string; source: unknown; target: unknown }[];
  /** Slice L8 counts: rows found by the re-read (every effective-dated slice), rows missing, target rows of the loaded people the load did not send. */
  found?: number;
  missing?: number;
  extra?: number;
  history_rows_sent?: number;
  history_rows_found?: number;
  failed_in_load?: number;
}
/** What undoing one entity's load takes: people or keys re-upserted from the before-image, keys deleted, keys that cannot be undone and why. */
export interface UndoEntity {
  entity: string;
  wave: number;
  effective_dated: boolean;
  restore_purge_type: "full" | "incremental";
  restore: number;
  delete: number;
  not_undoable: number;
  reasons: string[];
}
export interface Reconciliation {
  id?: string;
  status: string;
  entities: ReconEntity[];
  dqs: { source: number | null; projected_target: number | null; actual_target: number | null; reasons: string[] } | null;
  reason?: string | null;
  undo?: UndoEntity[] | null;
}
export interface PreflightStart { issues: MoveIssue[]; status: string; previous?: string | null }
/** Pilot: person data for ``per_cell`` users per (country, Paterson band, status) cell plus their managers. Server defaults the rest. */
export interface SampleBody { per_cell?: number; closure_cap?: number; active_status?: string[] }
export interface CreatePlanBody {
  source_system_id: string;
  target_system_id: string;
  modules: string[];
  mode: MoveMode;
  /** Omitted: full move. */
  sample?: SampleBody;
  /** The move project whose policy the plan copies. Server default "default". */
  project?: string;
  /** Countries whose person records never load. Omitted: the project's policy. */
  exclude_countries?: string[];
}

/** A move project's decisions, stored per project (api/services/migration/move_policy.py). Nothing here is code. */
export type MoveDecision = "D1" | "D2" | "D3" | "D5";
export interface MovePolicy {
  exclude_countries: string[];
  active_status: string[];
  decisions: MoveDecision[];
  not_in_source: string[];
  source_wins_stages: string[];
  jpb_labels: Record<string, string>;
  first_record: Record<string, string[]>;
  /** Move permission groups and role assignments (security data). Off by default. */
  move_security: boolean;
  /** The customer licenses SAP SuccessFactors Learning: Learning data goes to the archive file with its API route. */
  learning_licensed: boolean;
}
export interface MovePolicyOut { project: string; policy: MovePolicy; stored: boolean; updated_by: string | null; updated_at: string | null; stages: string[] }

export const moveKeys = {
  policy: (project: string) => ["next", "move", "policy", project] as const,
  systems: ["next", "move", "systems"] as const,
  plan: (id: string | null) => ["next", "move", "plan", id] as const,
  run: (id: string | null) => ["next", "move", "run", id] as const,
  approval: (id: string | null) => ["next", "move", "approval", id] as const,
  recon: (id: string | null) => ["next", "move", "recon", id] as const,
  undoApproval: (id: string | null) => ["next", "move", "undo-approval", id] as const,
};

/** A run is over when it is in one of these states; polling stops there. "stopping" keeps polling. */
export const RUN_DONE = ["completed", "failed", "stopped", "cancelled", "partial"];
const RECON_DONE = ["completed", "failed"];

/** A move never loses history: the plan always reads a full-history download of the source. */
export const createPlan = (b: CreatePlanBody) => apiClient.post<MovePlan>(`${BASE}/plans`, { ...b, history: "full" }).then((r) => r.data);
export const getPolicy = (project: string) => apiClient.get<MovePolicyOut>(`${BASE}/policies/${encodeURIComponent(project)}`).then((r) => r.data);
export const putPolicy = (project: string, p: MovePolicy) => apiClient.put<MovePolicyOut>(`${BASE}/policies/${encodeURIComponent(project)}`, p).then((r) => r.data);
export const usePolicy = (project: string) => useQuery({ queryKey: moveKeys.policy(project), queryFn: () => getPolicy(project), enabled: !!project });
export function useSavePolicy(project: string) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (p: MovePolicy) => putPolicy(project, p), onSuccess: (d) => qc.setQueryData(moveKeys.policy(project), d) });
}
export const listPlans = () => apiClient.get<MovePlan[]>(`${BASE}/plans`).then((r) => r.data);
export const getPlan = (id: string) => apiClient.get<MovePlan>(`${BASE}/plans/${id}`).then((r) => r.data);
export const runPreflight = (id: string) => apiClient.post<PreflightStart>(`${BASE}/plans/${id}/preflight`).then((r) => r.data);
export const startRun = (id: string, dry_run: boolean, waves?: number[]) => apiClient.post<MoveRun>(`${BASE}/plans/${id}/runs`, { dry_run, ...(waves ? { waves } : {}) }).then((r) => r.data);
export const getRun = (id: string) => apiClient.get<MoveRun>(`${BASE}/runs/${id}`).then((r) => r.data);
export const runAction = (id: string, a: "stop" | "resume" | "retry-failed") => apiClient.post<MoveRun>(`${BASE}/runs/${id}/${a}`).then((r) => r.data);
export const startReconcile = (id: string) => apiClient.post<{ id: string }>(`${BASE}/plans/${id}/reconcile`).then((r) => r.data);
export const getReconciliation = (id: string) => apiClient.get<Reconciliation>(`${BASE}/reconciliations/${id}`).then((r) => r.data);
export const startDelta = (id: string, since: string, dry_run: boolean) => apiClient.post<MoveRun>(`${BASE}/plans/${id}/delta`, { since, dry_run }).then((r) => r.data);

/** A filled collection template, with the zip of the files its file columns name, checked (`checkOnly`) or added to the plan. */
export async function uploadMoveTemplate(planId: string, file: File, zip: File | null, o: { checkOnly: boolean; skipFlagged: boolean }): Promise<TemplateCheck> {
  if (fixtureActive()) return (await import("@/lib/api/v2/fixtures/move")).fixtureTemplateCheck();
  const form = new FormData();
  form.append("file", file);
  if (zip) form.append("files", zip);
  form.append("check_only", String(o.checkOnly));
  form.append("skip_flagged", String(o.skipFlagged));
  const { data } = await uploadApiClient.post<TemplateCheck>(`${BASE}/plans/${planId}/templates`, form, { headers: { "Content-Type": "multipart/form-data" } });
  return data;
}
export const listMoveTemplates = (planId: string) => apiClient.get<TemplateUpload[]>(`${BASE}/plans/${planId}/templates`).then((r) => r.data);
export const withdrawMoveTemplate = (planId: string, id: string) => apiClient.delete<{ id: string; withdrawn: boolean }>(`${BASE}/plans/${planId}/templates/${id}`).then((r) => r.data);
export const useMoveTemplates = (planId: string) => useQuery({ queryKey: [...moveKeys.plan(planId), "templates"], queryFn: () => listMoveTemplates(planId) });


/** The four-eyes decision on a plan's current pre-flight (api/routes/instance_move.py). `decision` is null when none matches the current plan: a re-plan or a new pre-flight voids an earlier one. */
export interface LiveApproval {
  plan_id: string;
  preflight_hash: string;
  decision: "approved" | "rejected" | null;
  decided_by: string | null;
  decided_by_label: string | null;
  decided_at: string | null;
  comment: string | null;
  prepared_by: string | null;
  prepared_by_label: string | null;
}
export const getLiveApproval = (id: string) => apiClient.get<LiveApproval>(`${BASE}/plans/${id}/live-approval`).then((r) => r.data);
export const decideLiveApproval = (id: string, decision: "approved" | "rejected", comment?: string) =>
  apiClient.post(`${BASE}/plans/${id}/live-approval`, { decision, comment: comment || null }).then((r) => r.data);

/** The four-eyes decision on a reconciliation's undo plan (same shape as a live load's; `plan_id` is the reconciliation). */
export const getUndoApproval = (id: string) => apiClient.get<LiveApproval>(`${BASE}/reconciliations/${id}/undo-approval`).then((r) => r.data);
export const decideUndoApproval = (id: string, decision: "approved" | "rejected", comment?: string) =>
  apiClient.post(`${BASE}/reconciliations/${id}/undo-approval`, { decision, comment: comment || null }).then((r) => r.data);
/** Start an undo run: a dry run reports what it would send; a live one needs the undo's own approval. */
export const startUndo = (id: string, dry_run: boolean) => apiClient.post<MoveRun>(`${BASE}/reconciliations/${id}/undo`, { dry_run }).then((r) => r.data);

/** The server's own words for a refused call (422 same system, 409 safety check), else null. */
export function apiDetail(e: unknown): string | null {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof d === "string" && d ? d : null;
}

async function saveCsv(url: string, params: Record<string, string>, name: string) {
  const { data } = await uploadApiClient.get<Blob | string>(url, { params: { format: "csv", ...params }, responseType: "blob" });
  const href = URL.createObjectURL(data instanceof Blob ? data : new Blob([data], { type: "text/csv" }));
  const a = Object.assign(document.createElement("a"), { href, download: name });
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(href);
}

/** The failed rows as a CSV, saved through the browser. */
export const downloadErrors = (runId: string, entity?: string) =>
  saveCsv(`${BASE}/runs/${runId}/errors`, entity ? { entity } : {}, `move-errors-${runId}${entity ? `-${entity}` : ""}.csv`);

/** The per-record report (sent, SuccessFactors' answer, found by the re-read, fields that differ) as a CSV. */
export const downloadReconRecords = (reconId: string) => saveCsv(`${BASE}/reconciliations/${reconId}/records`, {}, `move-reconciliation-${reconId}.csv`);

/** Every value the cleansing changed, as a CSV. */
export const downloadCleansingLog = (runId: string) => saveCsv(`${BASE}/runs/${runId}/cleansing-log`, {}, `move-cleansing-log-${runId}.csv`);

/** The plan, read every 2 seconds while it is being built or its pre-flight check is queued. */
export const usePlan = (id: string | null) =>
  useQuery({
    queryKey: moveKeys.plan(id),
    queryFn: () => getPlan(id as string),
    enabled: !!id,
    refetchInterval: (q) => (q.state.data && (q.state.data.status === "building" || ["queued", "running"].includes(q.state.data.preflight?.status ?? "")) ? 2000 : false),
  });
/** The run, read every 2 seconds until it is over. */
export const useRun = (id: string | null) =>
  useQuery({ queryKey: moveKeys.run(id), queryFn: () => getRun(id as string), enabled: !!id, refetchInterval: (q) => (q.state.data && RUN_DONE.includes(q.state.data.status) ? false : 2000) });
/** The reconciliation, read every 2 seconds until it has completed or failed. */
export const useReconciliation = (id: string | null) =>
  useQuery({ queryKey: moveKeys.recon(id), queryFn: () => getReconciliation(id as string), enabled: !!id, refetchInterval: (q) => (q.state.data && RECON_DONE.includes(q.state.data.status) ? false : 2000) });

/** Mark a system as a migration target, or clear the mark. */
export function useSetTarget() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, target }: { id: string; target: boolean }) =>
      apiClient.patch<{ id: string; migration_target: boolean }>(`/api/v1/systems/${id}/migration-target`, { enabled: target }).then((r) => r.data),
    onSuccess: () => qc.invalidateQueries({ queryKey: moveKeys.systems }),
  });
}

/** The live-move decision for the plan as it stands now. */
export const useLiveApproval = (id: string | null) => useQuery({ queryKey: moveKeys.approval(id), queryFn: () => getLiveApproval(id as string), enabled: !!id });
export function useDecideLiveApproval(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { decision: "approved" | "rejected"; comment?: string }) => decideLiveApproval(id, v.decision, v.comment),
    onSettled: () => qc.invalidateQueries({ queryKey: moveKeys.approval(id) }),
  });
}

/** Why the live buttons are off, or null when an approval by someone else than `me` matches the plan. */
export function liveBlock(a: LiveApproval | undefined, me: string | null | undefined): string | null {
  if (!a) return t("Checking for a second user's approval.");
  if (a.decision === "rejected") return t("The approver rejected this plan. Run the pre-flight again to ask for a new decision.");
  if (a.decision !== "approved") return t("A second user must approve this plan and its current pre-flight before it can load for real.");
  if (me && a.decided_by === me) return t("You approved this move, so a different user must start the live run.");
  return null;
}

/** The undo decision for a reconciliation, and the mutation that records one. */
export const useUndoApproval = (id: string | null) => useQuery({ queryKey: moveKeys.undoApproval(id), queryFn: () => getUndoApproval(id as string), enabled: !!id });
export function useDecideUndoApproval(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { decision: "approved" | "rejected"; comment?: string }) => decideUndoApproval(id, v.decision, v.comment),
    onSettled: () => qc.invalidateQueries({ queryKey: moveKeys.undoApproval(id) }),
  });
}
