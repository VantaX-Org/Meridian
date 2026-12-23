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
  id: string; edition: Edition; run_id: string; export_id: string; wave_id: string | null; wave: string | null; stage: string | null; filename: string;
  records: number; objects: number; manifest_sha256: string; key_fingerprint: string; signature: string; ledger_through_seq: number | null;
  totals_agree: boolean | null; last_verified: { at: string; ok: boolean } | null; supersedes: string | null; created_at: string;
}
/** A decimal sum is written as a string, never a float. `withheld` marks a sum over personal amounts in a group of fewer than five records. */
export interface ValueTotal { field: string; type: "CURR" | "QUAN"; unit_field: string | null; unit: string | null; sum: string | null; withheld?: boolean; non_blank: number }
export interface ManifestObject { module: string; table: string; org_unit: string | null; records: number; key_hash_total: string; row_hash_total: string; value_totals: ValueTotal[] }
export interface LandedObject {
  table: string; org_unit: string | null; expected: number; found: number; missing: number; unexpected: number; key_hash_total_found: string;
  value_totals_found: ValueTotal[]; expected_differences: number; real_differences: number; totals_agree: boolean;
}
export interface Manifest {
  format: string; edition: Edition; pack_id: string; supersedes: string | null;
  load: { run_id: string; export_id: string; export_format: string; filename: string; wave: string | null; stage: string | null; exported_at: string; exported_by: string | null; approved_by: string | null; approved_at: string | null };
  target: { release: string | null; config_basis: string | null };
  objects: ManifestObject[];
  held_back: { module: string; table: string; records: number; by_cause: Record<string, number> }[];
  decisions: { ledger_through_seq: number; ledger_through_hash: string; applied: number; by_decision: Record<string, number>; applied_sha256: string };
  rules: { rule_set: string | null; versions_sha256: string; count: number };
  shadow: { predicted_fail: number; predicted_provisional: number } | null;
  landed?: { reconciliation_id: string; objects: LandedObject[]; accepted_by: string | null; accepted_at: string | null; shadow_match: { match_rate: number | null; precision: number | null; recall: number | null } | null };
  built_at: string;
}
export interface PackDetail extends PackSummary { manifest: Manifest; attachments: { name: string; sha256: string; bytes: number }[] }
export interface VerifyResult { ok: boolean; checks: { name: CheckName; ok: boolean; detail: string | null }[] }
export interface SigningKey { id: string; fingerprint: string; algorithm: string; created_at: string; retired_at: string | null; active: boolean }

export const listPacks = (q: { wave_id?: string; run_id?: string; limit?: number; after?: string } = {}): Promise<{ items: PackSummary[]; next: string | null }> => v2Get("/evidence/packs", q);
export const getPack = (id: string): Promise<PackDetail> => v2Get(`/evidence/packs/${encodeURIComponent(id)}`);
export const verifyPack = (id: string): Promise<VerifyResult> => v2Send("POST", `/evidence/packs/${encodeURIComponent(id)}/verify`);
export const downloadPack = (id: string, filename: string) => v2Download(`/evidence/packs/${encodeURIComponent(id)}/download`, undefined, filename.replace(/\.[^.]+$/, "") + "_evidence.zip");
export const buildPack = (exportId: string, edition: Edition = "handover"): Promise<{ job_id: string }> => v2Send("POST", `/migration/exports/${encodeURIComponent(exportId)}/evidence`, { edition });
export const listKeys = (): Promise<{ items: SigningKey[] }> => v2Get("/evidence/keys");
export const rotateKey = (): Promise<SigningKey> => v2Send("POST", "/evidence/keys/rotate");
export const downloadPublicKey = (id: string) => v2Download(`/evidence/keys/${encodeURIComponent(id)}/public.pem`, undefined, "meridian-evidence-public.pem");
