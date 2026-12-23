/**
 * Layers and rule packs (api/routes/rule_packs.py; Wave 5 spec sections 8 and 9.5). A pack holds no records and is signed.
 *   GET/POST /rule-layers, PUT/DELETE /rule-layers/{id}   GET /rules/{id}/layers   PUT/DELETE /rules/{id}/layers/{layer}
 *   GET /rule-layers/overrides?layer&module   POST /rule-packs/export   POST /rule-packs/import?dry_run=
 *   GET /rule-packs/history   GET/POST /rule-packs/keys, DELETE /rule-packs/keys/{id}
 */
import { v2Get, v2Send } from "./client";
import type { GateReview } from "./rule-gate";

export interface Layer { id: string; kind: "region" | "country"; code: string; name: string; countries: string[]; entries?: number }
export interface LayerList { enabled: boolean; layers: Layer[]; unresolved: string[] }
export type EntryAction = "disable" | "severity" | "body";
export interface LayerEntry { layer: string; action: EntryAction | null; severity: string | null; body: unknown; origin_pack: string | null; origin_version?: string | null; changed_locally: boolean; note?: string | null }
export interface RuleLayers {
  /** The organisational field the rule can be set by (BUKRS, WERKS, LAND1), or null when its table has none. */
  org_field: string | null; table?: string | null;
  global: { enabled: boolean; severity: string | null; body?: unknown };
  layers: LayerEntry[];
}
export interface Override { rule_id: string; module: string; layer: string; action: EntryAction; from: string | null; to: string | null; origin_pack: string | null; changed_locally: boolean }
export interface EntryBody { action: EntryAction; severity?: string | null; body?: unknown; note?: string }

export type SignerState = "tenant" | "vendor" | "none";
export interface SectionDiff { add: number; change: number; same: number; kept: number; items?: { key: string; state: "add" | "change" | "same" | "kept" | "conflict"; local_changed?: boolean; label?: string }[] }
export interface Guard { stripped: { rule_id: string; why: string }[]; excluded: { rule_id: string; why: string }[]; errors?: string[] }
export interface PackCheck {
  verified: boolean; signer: SignerState; key_id: string | null; reason: string | null; guard: Guard; unknown_rules: string[];
  sections: Record<string, SectionDiff>; totals: { add: number; change: number; same: number; kept: number };
  /** Label of the trusted key that signed it, and whether the file changed after signing. Optional: derived from `reason` when absent. */
  signer_label?: string | null; tampered?: boolean; pack?: { id: string; name: string; version: string };
}
export interface PackApplied extends PackCheck { applied: Record<string, number>; reviews: string[] }
export interface ExportRequest { pack_id: string; pack_version: string; name: string; description: string; layers: string[]; include: string[] }
export interface PackFile { format: string; version: number; pack: { id: string; version: string; name: string; description?: string; layers: string[] }; sections: Record<string, unknown>; guard: Guard; signature: { alg: string; signer: string; key_id: string; public_key?: string; signed_sha256?: string; value?: string } | null }
export interface PackRecord { id: string; pack_id: string; pack_version: string; name: string; sha256: string; signer?: SignerState; key_id: string | null; verified?: boolean; by_label: string | null; created_at: string }
export interface PackHistory { exports: PackRecord[]; imports: PackRecord[] }
export interface TrustedKey { id: string; key_id: string; label: string; public_key?: string; added_by_label?: string | null; created_at: string }
export interface PackKeys { own: { key_id: string; public_key: string } | null; trusted: TrustedKey[] }

const seg = (v: string) => encodeURIComponent(v);
export const listLayers = (): Promise<LayerList> => v2Get("/rule-layers");
export const saveLayer = (body: { kind: "region" | "country"; code: string; name: string; countries: string[] }, id?: string): Promise<Layer> => (id ? v2Send("PUT", `/rule-layers/${seg(id)}`, body) : v2Send("POST", "/rule-layers", body));
export const deleteLayer = (id: string): Promise<unknown> => v2Send("DELETE", `/rule-layers/${seg(id)}`);
export const getRuleLayers = (ruleId: string): Promise<RuleLayers> => v2Get(`/rules/${seg(ruleId)}/layers`);
export const saveEntry = (ruleId: string, layerId: string, body: EntryBody): Promise<LayerEntry> => v2Send("PUT", `/rules/${seg(ruleId)}/layers/${seg(layerId)}`, body);
export const deleteEntry = (ruleId: string, layerId: string): Promise<unknown> => v2Send("DELETE", `/rules/${seg(ruleId)}/layers/${seg(layerId)}`);
export const listOverrides = (q: { layer?: string; module?: string } = {}): Promise<{ items: Override[] }> => v2Get("/rule-layers/overrides", q);
/** The signed file is the response body. The caller saves it. */
export const exportPack = (body: ExportRequest): Promise<PackFile> => v2Send("POST", "/rule-packs/export", body);
/** `take` lists the conflicting item keys the importer chose to take from the pack; every other conflict keeps the local value. */
export const checkPack = (file: unknown): Promise<PackCheck> => v2Send("POST", "/rule-packs/import", file, { dry_run: true });
export const applyPack = (file: unknown, take: string[] = []): Promise<PackApplied> => v2Send("POST", "/rule-packs/import", file, { dry_run: false, take: take.join(",") });
export const getPackHistory = (): Promise<PackHistory> => v2Get("/rule-packs/history");
export const getPackKeys = (): Promise<PackKeys> => v2Get("/rule-packs/keys");
export const trustKey = (public_key: string, label: string): Promise<TrustedKey> => v2Send("POST", "/rule-packs/keys", { public_key, label });
export const removeKey = (id: string): Promise<unknown> => v2Send("DELETE", `/rule-packs/keys/${seg(id)}`);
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
