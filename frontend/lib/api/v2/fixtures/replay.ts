/** Snapshot manifest, replay and source guard fixtures, shaped like api/routes/snapshots.py, replays.py and source_guard.py. */
import type { Replay, ReplayDiffItem, ReplayDiffLine, ReplayRequest, SnapshotManifest, SourceGuardRun } from "../replay";

export const NONE_REPLAY = Symbol("not a replay path");

const ago = (days: number) => new Date(Date.now() - days * 86_400_000).toISOString();
const DIGEST = "3b7e9a41c05d8f2e6a1b94d7c0e53f8a2b6d1e9047c3a5f8d2e61b0794ac38ef";
const HEX = (n: number) => String(n).repeat(64).slice(0, 64);
const stored = (id: string) => id.endsWith("000000000001") ? null : id;
const fail404 = (): never => { throw Object.assign(new Error("not_found"), { status: 404, response: { status: 404, data: { detail: "not_found" } } }); };

const manifest = (id: string): SnapshotManifest => ({
  version_id: id, manifest_sha256: DIGEST, sealed_at: ago(2), sealed_by: "system", extraction_mode: "delta", system_id: null, baseline_version_id: null,
  table_count: 12, row_count: 418_332, bytes: 61_440_000, purged: false,
  objects: [{ kind: "table", table: "MARA", generation: 1, row_count: 61_816, bytes: 9_100_000, sha256: HEX(1), schema_hash: HEX(2), reason: null }],
  events: [{ event: "erased", table: "KNA1", detail: { tables: 2 }, at: ago(1) }],
  pending_tombstones: [], last_verified: id.endsWith("000000000005") ? { at: ago(1), ok: false } : { at: ago(1), ok: true },
});

const seed = (): Replay[] => [
  { id: "rp-1", version_id: "b0600000-0000-4000-8000-000000000006", kind: "replay", rules: "as_run", status: "done", ledger_seq: 5, modules: ["material_master"], rule_set: "2026.12", engine_version: "9.4.1", manifest_sha256: DIGEST,
    result_sha256: HEX(4), findings_sha256: HEX(5), records_sha256: HEX(6), worklist_sha256: HEX(7), counts: null, matches_original: true, diff: { findings_new: 0, findings_gone: 0, findings_changed: 0, records_new: 0, records_gone: 0 },
    guarantee: { byte_exact: true, reasons: [] }, error: null, requested_by_label: "Demo steward", created_at: ago(1), finished_at: ago(1) },
  { id: "rp-2", version_id: "b0600000-0000-4000-8000-000000000006", kind: "replay", rules: "current", status: "done", ledger_seq: 5, modules: ["material_master"], rule_set: "2026.12", engine_version: "9.4.1", manifest_sha256: DIGEST,
    result_sha256: HEX(8), findings_sha256: HEX(9), records_sha256: HEX(3), worklist_sha256: HEX(2), counts: null, matches_original: false, diff: { findings_new: 3, findings_gone: 1, findings_changed: 0, records_new: 212, records_gone: 40 },
    guarantee: { byte_exact: false, reasons: ["current_rules"] }, error: null, requested_by_label: "Aisha Dlamini", created_at: ago(0.5), finished_at: ago(0.5) },
];
let replays = seed();
let serial = 2;
export const resetReplayFixture = () => { replays = seed(); serial = 2; };

const GUARD: SourceGuardRun = { version_id: "b0600000-0000-4000-8000-000000000006", baseline_version_id: "b0500000-0000-4000-8000-000000000005", status: "done", decisions_checked: 120, flagged: 2, flagged_named: 1, tables_compared: 9, tables_not_compared: ["EKPO"], changedocs: true, field_detail: "partial", flagged_judged: 1, created_at: ago(2) };

const diffItem = (change: ReplayDiffItem["change"], key: string[], line: ReplayDiffLine): ReplayDiffItem =>
  ({ change, key, original: change === "new" ? null : line, replay: change === "gone" ? null : line });

export function replayRead(path: string, params: Record<string, unknown> = {}): unknown {
  const man = /^\/snapshots\/([^/]+)\/manifest$/.exec(path);
  if (man) { const id = stored(decodeURIComponent(man[1])); return id ? manifest(id) : fail404(); }
  if (path === "/replays") return { items: replays.map((r) => (params.version_id ? { ...r, version_id: String(params.version_id) } : r)).reverse() };
  const diff = /^\/replays\/([^/]+)\/diff$/.exec(path);
  if (diff) {
    const items: ReplayDiffItem[] = params.kind === "records"
      ? [diffItem(params.change as ReplayDiffItem["change"], ["MM-BUOM-001", "MATNR=100300"], { module: "material_master", check_id: "MM-BUOM-001", record_key: "MATNR=100300" })]
      : [diffItem(params.change as ReplayDiffItem["change"], ["material_master", "MM-GRP-002"], { module: "material_master", check_id: "MM-GRP-002" })];
    return { items, next: null };
  }
  const one = /^\/replays\/([^/]+)$/.exec(path);
  if (one) return replays.find((r) => r.id === decodeURIComponent(one[1])) ?? fail404();
  if (path === "/source-guard/runs") return { items: [GUARD] };
  return NONE_REPLAY;
}

export function replayWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  if (method !== "POST" || path !== "/replays") return NONE_REPLAY;
  const b = body as unknown as ReplayRequest;
  serial += 1;
  const id = `rp-${serial}`;
  replays = [...replays, { ...replays[0], id, version_id: b.version_id, rules: b.rules, ledger_seq: b.ledger_seq ?? 5, created_at: new Date().toISOString(), finished_at: new Date().toISOString(),
    matches_original: b.rules === "as_run", guarantee: b.rules === "as_run" ? { byte_exact: true, reasons: [] } : { byte_exact: false, reasons: ["current_rules"] } }];
  return { id, job_id: `job-${id}` };
}

export function replayDownload(path: string): { name: string; text: string } | undefined {
  const m = /^\/replays\/([^/]+)\/download$/.exec(path);
  return m ? { name: `replay-${decodeURIComponent(m[1])}.jsonl`, text: "{}\n" } : undefined;
}
