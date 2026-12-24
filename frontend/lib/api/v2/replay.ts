/**
 * Snapshot, replay and source guard client (api/routes/snapshots.py, replays.py and source_guard.py, prefix /api/v1).
 *   GET  /snapshots/{version_id}/manifest   (404 when the extraction was stored before digests were kept)
 *   POST /replays                           (202; runs the rules again on the stored data)
 *   GET  /replays?version_id=, /replays/{id}, /replays/{id}/diff, /replays/{id}/download?part=
 *   GET  /source-guard/runs                 (signed-off records edited in SAP since their decision)
 */
import { v2Download } from "./download";
import { v2Get, v2Send } from "./client";

export interface ManifestObject { kind: string; table: string; generation: number; row_count: number; bytes: number; sha256: string; schema_hash: string | null; reason: string | null }
export interface ManifestEvent { event: string; table: string | null; detail: Record<string, unknown> | null; at: string }
export interface SnapshotManifest {
  version_id: string;
  manifest_sha256: string;
  sealed_at: string;
  sealed_by: string | null;
  extraction_mode: string;
  system_id: string | null;
  baseline_version_id: string | null;
  table_count: number;
  row_count: number;
  bytes: number;
  purged: boolean;
  objects: ManifestObject[];
  events: ManifestEvent[];
  pending_tombstones: string[];
  last_verified: { at: string; ok: boolean } | null;
}

export type ReplayRules = "as_run" | "current";
export type ReplayPart = "findings" | "records" | "worklist";
export type ReplayReason = "engine_version" | "erasure_applied" | "inputs_reconstructed" | "current_rules" | "shared_files";
export interface Replay {
  id: string;
  version_id: string;
  kind: "original" | "replay";
  rules: ReplayRules;
  status: "queued" | "running" | "done" | "failed";
  ledger_seq: number;
  modules: string[];
  rule_set: string | null;
  engine_version: string | null;
  manifest_sha256: string | null;
  result_sha256: string | null;
  findings_sha256: string | null;
  records_sha256: string | null;
  worklist_sha256: string | null;
  counts: Record<string, unknown> | null;
  matches_original: boolean | null;
  diff: { findings_new: number; findings_gone: number; findings_changed: number; records_new: number; records_gone: number; records_changed?: number } | null;
  guarantee: { byte_exact?: boolean; reasons?: ReplayReason[] };
  error: string | null;
  requested_by_label: string | null;
  created_at: string;
  finished_at: string | null;
}
export interface ReplayRequest { version_id: string; rules: ReplayRules; ledger_seq: number | null; modules: string[] | null }
/** One canonical line of a replay file (a finding or a record), as the engine writes it. */
export interface ReplayDiffLine { module?: string | null; check_id: string; record_key?: string | null; [k: string]: unknown }
/** `key` is [module, check_id] for findings and [check_id, record_key] for records; `original` is null when new, `replay` when gone. */
export interface ReplayDiffItem { change: "new" | "gone" | "changed"; key: string[]; original: ReplayDiffLine | null; replay: ReplayDiffLine | null }
export type DiffKind = "findings" | "records";
export type DiffChange = "new" | "gone" | "changed";

export interface SourceGuardRun {
  version_id: string;
  baseline_version_id: string | null;
  status: "done" | "skipped" | "failed";
  decisions_checked: number;
  flagged: number;
  flagged_named: number;
  tables_compared: number;
  tables_not_compared: string[];
  changedocs: boolean;
  /** How much of the changed field detail the check read: none, partial (cut at the row cap) or full. Absent on an older API. */
  field_detail?: "none" | "partial" | "full";
  /** Reviews opened because the judged field itself was changed. */
  flagged_judged?: number;
  created_at: string;
}

const seg = (v: string) => encodeURIComponent(v);

export const getSnapshotManifest = (versionId: string): Promise<SnapshotManifest> => v2Get(`/snapshots/${seg(versionId)}/manifest`);
export const postReplay = (body: ReplayRequest): Promise<{ id: string; job_id: string }> => v2Send("POST", "/replays", body);
export const getReplays = (versionId: string): Promise<{ items: Replay[] }> => v2Get("/replays", { version_id: versionId });
export const getReplay = (id: string): Promise<Replay> => v2Get(`/replays/${seg(id)}`);
export const getReplayDiff = (id: string, kind: DiffKind, change: DiffChange, limit = 200, after?: string): Promise<{ items: ReplayDiffItem[]; next: string | null }> =>
  v2Get(`/replays/${seg(id)}/diff`, { kind, change, limit, after });
export const downloadReplayPart = (id: string, part: ReplayPart): Promise<string> => v2Download(`/replays/${seg(id)}/download`, { part }, `replay-${part}.jsonl`);
export const getSourceGuardRuns = (systemId?: string, limit = 20): Promise<{ items: SourceGuardRun[] }> => v2Get("/source-guard/runs", { system_id: systemId, limit });
