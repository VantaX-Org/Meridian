/**
 * Layers and rule packs (api/routes/rule_packs.py; Wave 5 spec sections 8 and 9.5). A pack holds no records and is signed.
 *   GET/POST /rule-layers, PUT/DELETE /rule-layers/{id}   GET /rules/{id}/layers   PUT/DELETE /rules/{id}/layers/{layer}
 *   GET /rule-layers/overrides?rule_id   POST /rule-packs/export   POST /rule-packs/import?dry_run= { pack, sections?, take? }
 *   A body entry answers 409 { detail: { detail: "sample_review_required", review } } (nested: an HTTPException).
 *   GET /rule-packs/history   GET/POST /rule-packs/keys, DELETE /rule-packs/keys/{id}
 */
import { v2Get, v2Send } from "./client";
import type { GateReview } from "./rule-gate";

export interface Layer { id: string; kind: "region" | "country"; code: string; name: string; countries: string[]; created_by_label?: string | null; updated_at?: string | null; entries?: number }
/** `enabled` is MERIDIAN_RULE_LAYERS; `unresolved` are the layers the newest run could not place on company codes or plants. */
export interface LayerList { enabled: boolean; items: Layer[]; unresolved: string[] }
export type EntryAction = "disable" | "severity" | "body";
/** One layer entry as `rule_pack.overrides` returns it (also the `entry` of a rule's layer row). */
export interface Override {
  layer: string; rule_id: string; action: EntryAction; severity: string | null; body: unknown; note: string | null;
  origin_pack: string | null; origin_version: string | null; changed_locally: boolean; differs_from: string | null;
  updated_by: string | null; updated_at: string | null;
}
/** A region or country row of one rule: the layer and its entry, if any. `layer` is `kind:code`. */
export interface LayerRow { layer: string; kind: "region" | "country"; code: string; name: string; countries: string[]; layer_id: string; entry: Override | null }
export interface RuleLayers {
  rule_id: string;
  /** The organisational field the rule can be set by (BUKRS, WERKS, LAND1), or null when its table has none. */
  org_field: string | null; can_layer: boolean;
  global: { enabled: boolean; severity: string | null; has_tenant_body: boolean };
  regions: LayerRow[]; countries: LayerRow[];
}
export interface EntryBody { action: EntryAction; severity?: string | null; body?: unknown; note?: string }

export type SignerState = "tenant" | "vendor" | "none";
/** Why a pack does not verify (rule_pack.verify `code`); null when it does. */
export type VerifyCode = "unsigned" | "tampered" | "vendor_invalid" | "unknown_signer" | "key_mismatch" | "untrusted_key" | "unreadable";
export interface SectionDiff { add: number; change: number; same: number; kept: number; items?: { key: string; change: "add" | "change" | "same"; before: unknown; after: unknown }[] }
/** An entry the pack would change that was also changed here (or made here) since an earlier pack. Take it with `${section}:${key}`. */
export interface PackConflict { section: string; key: string; changed_locally: boolean; from_pack: string | null }
export interface PackDiff { sections: Record<string, SectionDiff>; totals: { add: number; change: number; same: number; kept: number }; conflicts: PackConflict[] }
/** What the export left out; an old or foreign pack may carry an empty object. */
export interface Guard { stripped?: { rule_id: string; why: string }[]; excluded?: { rule_id: string; why: string }[] }
/** The answer of POST /rule-packs/import?dry_run=true. */
export interface PackCheck {
  dry_run: true; verified: boolean; signer: SignerState; key_id: string | null; reason: string | null; code: VerifyCode | null;
  can_apply: boolean; unverified_allowed: boolean; diff: PackDiff; guard: Guard;
  pack: { id: string; name?: string; version: string; description?: string; layers?: string[] } | null;
}
/** The answer of POST /rule-packs/import?dry_run=false: per section counts, rules that now wait for a sample review. */
export interface PackApplied {
  dry_run: false; applied: Record<string, { added: number; changed: number; skipped: number; reviews: number }>;
  reviews: { key: string; review: string | null }[]; unknown_rules: string[]; refused: { section: string; key: string; why: string }[];
  conflicts: PackConflict[]; verified: boolean; signer: SignerState; key_id: string | null; sha256: string;
  diff: { add: number; change: number; same: number; kept: number }; policy_applied?: unknown;
}
export interface ExportRequest { pack_id: string; pack_version: string; name: string; description: string; layers: string[]; include: string[] }
export interface PackFile { format: string; version: number; pack: { id: string; version: string; name: string; description?: string; layers: string[] }; sections: Record<string, unknown>; guard: Guard; signature: { alg: string; signer: string; key_id: string; public_key?: string; signed_sha256?: string; value?: string } | null }
export interface PackExport { id: string; pack_id: string; pack_version: string; name: string; layers: string[]; counts: Record<string, number>; sha256: string; key_id: string | null; created_by_label: string | null; created_at: string }
export interface PackImport { id: string; pack_id: string; pack_version: string; name: string; sha256: string; signer: SignerState; key_id: string | null; verified: boolean; imported_by_label: string | null; created_at: string }
export interface PackHistory { exports: PackExport[]; imports: PackImport[] }
export interface TrustedKey { id: string; key_id: string; label: string; public_key?: string; added_by_label?: string | null; created_at: string }
export interface PackKeys { own: { key_id: string; public_key: string } | null; trusted: TrustedKey[] }

const seg = (v: string) => encodeURIComponent(v);
export const listLayers = (): Promise<LayerList> => v2Get("/rule-layers");
/** A new layer takes all four values; changing one (`id`) takes the name and, for a region, the countries only. */
export const saveLayer = (body: { kind: "region" | "country"; code: string; name: string; countries: string[] }, id?: string): Promise<Layer> => (id ? v2Send("PUT", `/rule-layers/${seg(id)}`, { name: body.name, countries: body.countries }) : v2Send("POST", "/rule-layers", body));
export const deleteLayer = (id: string): Promise<unknown> => v2Send("DELETE", `/rule-layers/${seg(id)}`);
export const getRuleLayers = (ruleId: string): Promise<RuleLayers> => v2Get(`/rules/${seg(ruleId)}/layers`);
export const saveEntry = (ruleId: string, layerId: string, body: EntryBody): Promise<{ id: string; field: string }> => v2Send("PUT", `/rules/${seg(ruleId)}/layers/${seg(layerId)}`, body);
export const deleteEntry = (ruleId: string, layerId: string): Promise<unknown> => v2Send("DELETE", `/rules/${seg(ruleId)}/layers/${seg(layerId)}`);
export const listOverrides = (q: { rule_id?: string } = {}): Promise<{ items: Override[] }> => v2Get("/rule-layers/overrides", q);
/** The signed file is the response body. The caller saves it. */
export const exportPack = (body: ExportRequest): Promise<PackFile> => v2Send("POST", "/rule-packs/export", body);
/** The pack travels in the body as `{ pack }`; `dry_run` is a query parameter. `take` lists `${section}:${key}` of the conflicts the importer takes from the pack; every other conflict keeps the local value. */
export const checkPack = (pack: unknown): Promise<PackCheck> => v2Send("POST", "/rule-packs/import", { pack }, { dry_run: true });
export const applyPack = (pack: unknown, take: string[] = []): Promise<PackApplied> => v2Send("POST", "/rule-packs/import", { pack, take }, { dry_run: false });
export const getPackHistory = (): Promise<PackHistory> => v2Get("/rule-packs/history");
export const getPackKeys = (): Promise<PackKeys> => v2Get("/rule-packs/keys");
/** The administrator confirms the key id the exporter read out; a mismatch is refused (422). */
export const trustKey = (public_key: string, key_id: string, label: string): Promise<{ id: string; key_id: string; label: string }> => v2Send("POST", "/rule-packs/keys", { public_key, key_id, label });
export const removeKey = (key_id: string): Promise<unknown> => v2Send("DELETE", `/rule-packs/keys/${seg(key_id)}`);
export type { GateReview };

/** Saves a pack file in the browser as `<pack id>-<pack version>.mrp.json`. */
export function savePackFile(file: PackFile): string {
  const name = `${file.pack.id}-${file.pack.version}.mrp.json`;
  if (typeof URL !== "undefined" && typeof URL.createObjectURL === "function") {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(file, null, 2)], { type: "application/json" }));
    a.download = name;
    a.click();
    URL.revokeObjectURL(a.href);
  }
  return name;
}
