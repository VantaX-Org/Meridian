/** Signed evidence pack fixtures, shaped like api/routes/evidence.py. Building, verifying and rotating change the fixture. */
import type { PackDetail, PackSummary, SigningKey } from "../evidence";

export const NONE_EVIDENCE_PACK = Symbol("not an evidence pack path");

const ago = (d: number) => new Date(Date.now() - d * 86_400_000).toISOString();
const hex = (c: string) => c.repeat(64);
const FP1 = "9f2c41d7e0b3a85c6d17f4a2b9e08c3d5a71f6e4b2d9083c7a1e5f40d2b86c19";
const sum = (n: number): PackSummary => ({
  id: `ep-${n}`, edition: n === 1 ? "handover" : "landed", run_id: "mig-0002", export_id: "exp-0001", wave_id: "w-2", wave: "Wave 2: master data", stage: "mock1", filename: "material_master_cockpit.xlsx",
  records: 42_139, objects: 4, manifest_sha256: n === 1 ? "a1b2c3d4".padEnd(64, "e") : "c0ffee12".padEnd(64, "d"), key_fingerprint: FP1, signature: hex("5"), ledger_through_seq: 1_204, totals_agree: n === 1 ? null : false,
  last_verified: { at: ago(0), ok: true }, supersedes: n === 1 ? null : "ep-1", created_at: ago(n === 1 ? 2 : 0),
});
const detail = (id: string): PackDetail => ({
  ...(id === "ep-1" ? sum(1) : sum(2)),
  manifest: {
    format: "meridian-evidence/1", edition: id === "ep-1" ? "handover" : "landed", pack_id: id, supersedes: id === "ep-1" ? null : "ep-1",
    load: { run_id: "mig-0002", export_id: "exp-0001", export_format: "s4_migration_cockpit", filename: "material_master_cockpit.xlsx", wave_id: "wave-2", wave: "Wave 2: master data", stage: "mock1", exported_at: ago(2), exported_by: "Load lead", approved_by: "Programme lead", approved_at: ago(2) },
    target: { system_id: null, release: "s4hana", config_basis: "live" },
    objects: [
      { module: "material_master", table: "MARA", org_unit: "(client)", records: 31_500, key_hash_total: hex("a"), row_hash_total: hex("b"), value_totals: [{ field: "BRGEW", type: "QUAN", unit_field: "GEWEI", unit: "KG", sum: "1204331.500", non_blank: 31_200 }, { field: "BRGEW", type: "QUAN", unit_field: "GEWEI", unit: "G", sum: "88120.000", non_blank: 300 }] },
      { module: "material_master", table: "MBEW", org_unit: "1000", records: 9_000, key_hash_total: hex("c"), row_hash_total: hex("d"), value_totals: [{ field: "VERPR", type: "CURR", unit_field: "WAERS", unit: "EUR", sum: "5120044.20", non_blank: 8_000 }, { field: "VERPR", type: "CURR", unit_field: "WAERS", unit: "USD", sum: "880310.00", non_blank: 1_000 }] },
      { module: "business_partner", table: "BUT000", org_unit: "(client)", records: 16_710, key_hash_total: hex("e"), row_hash_total: hex("f"), value_totals: [] },
    ],
    held_back: [{ module: "material_master", table: "MARA", records: 12, by_cause: { check_table_value: 9, key_collision: 3 } }],
    decisions: { ledger_through_seq: 1_204, ledger_through_hash: hex("7"), applied: 318, by_decision: { accept: 200, fix_value: 90, reject: 8, waive: 20 }, applied_sha256: hex("8") },
    rules: { rule_set: "2026.12", versions_sha256: hex("9"), count: 18_995 },
    shadow: { predicted_fail: 308, predicted_provisional: 1_367, predicted_sha256: hex("5") },
    ...(id === "ep-1" ? {} : { landed: { reconciliation_id: "rc-1", accepted_by: "Programme lead", accepted_at: ago(0), shadow_match: { match_rate: 0.997, precision: 0.877, recall: 0.75, tp: 270, fp: 38, fn: 90, tn: 41_741 }, totals_agree: false, tables: [{ table: "MARA", comparable: true, reason: null, unexpected: 0, expected_differences: 4, real_differences: 2 }, { table: "BUT000", comparable: true, reason: null, unexpected: 0, expected_differences: 0, real_differences: 0 }], objects: [
      { table: "MARA", org_unit: "(client)", expected: 31_500, found: 31_488, missing: 12, key_hash_total_found: hex("a"), value_totals_found: [{ field: "BRGEW", type: "QUAN" as const, unit_field: "GEWEI", unit: "KG", sum: "1204301.500", non_blank: 31_190 }], value_differences: [{ field: "BRGEW", unit: "KG", expected: "1204331.500", found: "1204301.500" }], comparable: true, totals_agree: false },
      { table: "BUT000", org_unit: "(client)", expected: 16_710, found: 16_710, missing: 0, key_hash_total_found: hex("e"), value_totals_found: [], value_differences: [], comparable: true, totals_agree: true },
    ] } }),
    built_at: ago(0),
  },
  attachments: [{ name: "rules.jsonl", sha256: hex("1"), bytes: 1_204_331 }, { name: "decisions.jsonl", sha256: hex("2"), bytes: 88_120 }],
});
let packs: PackSummary[] = [];
let keys: SigningKey[] = [];
let failVerify = false;
export const resetEvidencePackFixture = () => { packs = [sum(1), sum(2)]; keys = [{ id: "sk-1", fingerprint: FP1, algorithm: "ed25519", created_at: ago(120), retired_at: null, active: true }]; failVerify = false; };
resetEvidencePackFixture();
/** Test hook: make the next verification fail on the signature check. */
export const failNextVerify = () => { failVerify = true; };
const nf = () => Object.assign(new Error("not_found"), { status: 404, response: { status: 404, data: { detail: "not_found" } } });

export function evidencePackRead(path: string, params: Record<string, unknown> = {}): unknown {
  if (path === "/evidence/packs") return { items: packs.filter((p) => (!params.run_id || p.run_id === params.run_id) && (!params.wave_id || p.wave_id === params.wave_id)), next: null };
  const one = /^\/evidence\/packs\/([^/]+)$/.exec(path);
  if (one) { if (!packs.some((p) => p.id === one[1])) throw nf(); return { ...detail(one[1]), ...packs.find((p) => p.id === one[1]) }; }
  if (path === "/evidence/keys") return { items: keys };
  return NONE_EVIDENCE_PACK;
}

export function evidencePackWrite(method: string, path: string): unknown {
  const v = /^\/evidence\/packs\/([^/]+)\/verify$/.exec(path);
  if (method === "POST" && v) {
    const ok = !failVerify;
    failVerify = false;
    const names = ["manifest_hash", "signature", "audit_anchor", "ledger_head", "attachments", "files"] as const;
    return { ok, checks: names.map((name) => ({ name, ok: ok || name !== "signature", detail: ok || name !== "signature" ? (name === "files" ? "pruned" : null) : "The signature does not match the manifest hash." })) };
  }
  if (method === "POST" && /^\/migration\/exports\/[^/]+\/evidence$/.test(path)) return { job_id: "job-ev" };
  if (method === "POST" && path === "/evidence/keys/rotate") {
    keys = keys.map((k) => (k.active ? { ...k, active: false, retired_at: ago(0) } : k));
    const k: SigningKey = { id: `sk-${keys.length + 1}`, fingerprint: "b7d3e1f0".padEnd(64, "4"), algorithm: "ed25519", created_at: ago(0), retired_at: null, active: true };
    keys = [k, ...keys];
    return k;
  }
  return NONE_EVIDENCE_PACK;
}

export function evidencePackDownload(path: string): { name: string; text: string } | undefined {
  if (/^\/evidence\/packs\/[^/]+\/download$/.test(path)) return { name: "evidence.zip", text: "Fixture evidence pack\n" };
  if (/^\/evidence\/keys\/[^/]+\/public\.pem$/.test(path)) return { name: "meridian-evidence-public.pem", text: "-----BEGIN PUBLIC KEY-----\nFIXTURE\n-----END PUBLIC KEY-----\n" };
  return undefined;
}
