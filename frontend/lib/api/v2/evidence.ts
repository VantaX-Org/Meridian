/**
 * Signed evidence pack client (api/routes/evidence.py, prefix /api/v1; Wave 4 spec sections 8 and 9.4).
 * The signature proves a pack was not changed after signing by anyone without the tenant's private key. It does not
 * prove the key was never misused by someone holding both the database owner role and the key-encryption key.
 */
import { v2Download } from "./download";
import { v2Get, v2Send } from "./client";

export type Edition = "handover" | "landed";
export type CheckName = "manifest_hash" | "signature" | "audit_anchor" | "ledger_head" | "attachments" | "files";

export interface PackSummary {
  id: string; edition: Edition; run_id: string; export_id: string; wave_id: string | null; wave: string | null; stage: string | null; filename: string | null;
  records: number; objects: number; manifest_sha256: string; key_fingerprint: string; signature: string; ledger_through_seq: number | null;
  totals_agree: boolean | null; last_verified: { at: string; ok: boolean } | null; supersedes: string | null; created_at: string;
}
/** A decimal sum is written as a string, never a float. `withheld` marks a sum over personal amounts in a group of fewer than five records. */
export interface ValueTotal { field: string; type: "CURR" | "QUAN"; unit_field: string | null; unit: string | null; sum: string | null; withheld?: boolean; non_blank: number; unparsed?: number }
export interface ManifestObject { module: string; table: string; org_unit: string; records: number; key_hash_total: string | null; row_hash_total: string; value_totals: ValueTotal[] }
/** `found`, `missing` and `key_hash_total_found` are null when the target table could not be compared (`comparable` false). */
export interface LandedObject {
  table: string; org_unit: string; expected: number; found: number | null; missing: number | null; key_hash_total_found: string | null;
  value_totals_found: ValueTotal[]; value_differences: { field: string; unit: string | null; expected: string | null; found: string | null }[];
  comparable: boolean; totals_agree: boolean;
}
export interface LandedTable { table: string; comparable: boolean; reason: string | null; unexpected: number | null; expected_differences: number | null; real_differences: number | null }
export interface Manifest {
  format: string; edition: Edition; pack_id: string; supersedes: string | null;
  load: { run_id: string; export_id: string; export_format: string; filename: string | null; wave_id: string | null; wave: string | null; stage: string | null; exported_at: string | null; exported_by: string | null; approved_by: string | null; approved_at: string | null };
  target: { system_id: string | null; release: string | null; config_basis: string | null };
  objects: ManifestObject[];
  held_back: { module: string; table: string; records: number; by_cause: Record<string, number> }[];
  decisions: { ledger_through_seq: number; ledger_through_hash: string; applied: number; by_decision: Record<string, number>; applied_sha256: string };
  rules: { rule_set: string | null; versions_sha256: string; count: number };
  shadow: { predicted_fail: number; predicted_provisional: number; predicted_sha256: string | null } | null;
  landed?: { reconciliation_id: string; objects: LandedObject[]; tables: LandedTable[]; totals_agree: boolean; accepted_by: string | null; accepted_at: string | null; shadow_match: { match_rate: number | null; precision: number | null; recall: number | null; tp: number; fp: number; fn: number; tn: number } | null };
  built_at: string;
}
export interface PackDetail extends PackSummary { manifest: Manifest; attachments: { name: string; sha256: string; bytes: number }[] }
export interface VerifyResult { ok: boolean; checks: { name: CheckName; ok: boolean; detail: string }[] }
export interface SigningKey { id: string; fingerprint: string; algorithm: string; created_at: string | null; retired_at: string | null; active: boolean }

export const listPacks = (q: { wave_id?: string; run_id?: string; limit?: number; after?: string } = {}): Promise<{ items: PackSummary[]; next: string | null }> => v2Get("/evidence/packs", q);
export const getPack = (id: string): Promise<PackDetail> => v2Get(`/evidence/packs/${encodeURIComponent(id)}`);
export const verifyPack = (id: string): Promise<VerifyResult> => v2Send("POST", `/evidence/packs/${encodeURIComponent(id)}/verify`);
export const downloadPack = (id: string, filename: string) => v2Download(`/evidence/packs/${encodeURIComponent(id)}/download`, undefined, filename.replace(/\.[^.]+$/, "") + "_evidence.zip");
export const buildPack = (exportId: string, edition: Edition = "handover", reconciliationId?: string): Promise<{ job_id: string }> => v2Send("POST", `/migration/exports/${encodeURIComponent(exportId)}/evidence`, { edition, reconciliation_id: reconciliationId }); // 409 {detail:{pack_id}} when the pack exists
export const listKeys = (): Promise<{ items: SigningKey[] }> => v2Get("/evidence/keys");
export const rotateKey = (): Promise<SigningKey> => v2Send("POST", "/evidence/keys/rotate");
export const downloadPublicKey = (id: string) => v2Download(`/evidence/keys/${encodeURIComponent(id)}/public.pem`, undefined, "meridian-evidence-public.pem");
