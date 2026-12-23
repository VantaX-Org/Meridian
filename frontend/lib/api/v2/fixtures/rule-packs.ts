/** Layer and rule pack fixtures, shaped like api/routes/rule_packs.py (Wave 5 spec 9.5). A file named `tampered` in its pack name fails verification. */
import type { Layer, LayerRow, Override, PackApplied, PackCheck, PackFile, PackHistory, PackKeys, RuleLayers, VerifyCode } from "../rule-packs";

export const NONE_RULE_PACKS = Symbol("not a rule pack path");
const ago = (d: number) => new Date(Date.now() - d * 86_400_000).toISOString();
const nf = () => Object.assign(new Error("not_found"), { status: 404, response: { status: 404, data: { detail: "not_found" } } });
const bad = (detail: string) => Object.assign(new Error(detail), { status: 422, response: { status: 422, data: { detail } } });
const KEY = "9f2c4a1b7d3e5f60";
let layers: Layer[] = [];
let history: PackHistory = { exports: [], imports: [] };
let trusted: PackKeys["trusted"] = [];
export const resetRulePacksFixture = () => {
  layers = [{ id: "ly-1", kind: "region", code: "EMEA", name: "Europe, Middle East and Africa", countries: ["ZA", "DE"], entries: 2 }, { id: "ly-2", kind: "country", code: "ZA", name: "South Africa", countries: [], entries: 1 }];
  history = { exports: [{ id: "rx-1", pack_id: "finance-core", pack_version: "2", name: "Finance core", layers: ["global"], counts: { toggles: 3 }, sha256: "ab".repeat(32), key_id: KEY, created_by_label: "Demo admin", created_at: ago(5) }], imports: [] };
  trusted = [{ id: "tk-1", key_id: "11aa22bb33cc44dd", label: "Group template tenant", created_at: ago(30), added_by_label: "Demo admin" }];
};
resetRulePacksFixture();

const ov = (layer: string, o: Partial<Override>): Override => ({ layer, rule_id: "FI021", action: "severity", severity: "high", body: null, note: null, origin_pack: "finance-core", origin_version: "2", changed_locally: false, differs_from: null, updated_by: "Demo admin", updated_at: ago(5), ...o });
const OVERRIDES: Override[] = [ov("region:EMEA", {}), ov("country:ZA", { action: "disable", severity: null, changed_locally: true, differs_from: "pack finance-core 2" })];
const row = (l: Layer, entry: Override | null): LayerRow => ({ layer: `${l.kind}:${l.code}`, kind: l.kind, code: l.code, name: l.name, countries: l.countries, layer_id: l.id, entry });
const ruleLayers = (rule: string): RuleLayers => {
  const org = rule === "MM142" ? null : "BUKRS";
  const rows = layers.map((l) => row(l, org ? OVERRIDES.find((o) => o.layer === `${l.kind}:${l.code}`) ?? null : null));
  return { rule_id: rule, org_field: org, can_layer: !!org, global: { enabled: true, severity: org ? "medium" : "high", has_tenant_body: false }, regions: rows.filter((x) => x.kind === "region"), countries: rows.filter((x) => x.kind === "country") };
};
const GUARD = { stripped: [{ rule_id: "MM077", why: "The list of allowed values holds record values." }, { rule_id: "MM081", why: "The list of allowed values holds record values." }], excluded: [] };
const check = (file: Record<string, unknown>): PackCheck => {
  const pack = (file.pack ?? {}) as { id?: string; name?: string; version?: string };
  const sig = file.signature as { signer?: string; key_id?: string } | null;
  const tampered = /tampered/i.test(String(pack.name ?? ""));
  const signer = sig?.signer === "vendor" ? "vendor" : sig?.signer === "tenant" ? "tenant" : "none";
  const known = signer === "vendor" || (signer === "tenant" && (sig?.key_id === KEY || trusted.some((k) => k.key_id === sig?.key_id)));
  const verified = !!sig && known && !tampered;
  const code: VerifyCode | null = !sig ? "unsigned" : tampered ? "tampered" : !known ? "untrusted_key" : null;
  return {
    dry_run: true, verified, signer, key_id: sig?.key_id ?? null, code, can_apply: verified, unverified_allowed: false,
    reason: code === "unsigned" ? "The pack is not signed." : code === "tampered" ? "The pack was changed after it was signed." : code === "untrusted_key" ? `The signing key ${sig?.key_id} is not trusted by this tenant.` : null,
    guard: GUARD,
    diff: {
      sections: { layers: { add: 1, change: 0, same: 1, kept: 0 }, toggles: { add: 2, change: 1, same: 0, kept: 3 }, entries: { add: 1, change: 1, same: 0, kept: 0 } },
      totals: { add: 4, change: 2, same: 1, kept: 3 }, conflicts: [{ section: "entries", key: "country:ZA:FI021", changed_locally: true, from_pack: "finance-core 2" }],
    },
    pack: { id: pack.id ?? "pack", name: pack.name ?? "Pack", version: pack.version ?? "1" },
  };
};

export function rulePacksRead(path: string, params: Record<string, unknown> = {}): unknown {
  if (path === "/rule-layers") return { enabled: true, items: layers, unresolved: [] };
  if (path === "/rule-layers/overrides") return { items: OVERRIDES.filter((o) => !params.rule_id || o.rule_id === params.rule_id) };
  const rl = /^\/rules\/([^/]+)\/layers$/.exec(path);
  if (rl) return ruleLayers(rl[1]);
  if (path === "/rule-packs/history") return history;
  if (path === "/rule-packs/keys") return { own: { key_id: KEY, public_key: "kV3mR0vQz1c0hB7Qm0a1Zr6Xn8Yd2uXo5sTq9LwEoP4=" }, trusted } satisfies PackKeys;
  return NONE_RULE_PACKS;
}

export function rulePacksWrite(method: string, path: string, body: Record<string, unknown>, query: Record<string, unknown> = {}): unknown {
  if (method === "POST" && path === "/rule-layers") { const l: Layer = { id: `ly-${layers.length + 1}`, kind: body.kind as Layer["kind"], code: String(body.code), name: String(body.name), countries: (body.countries as string[]) ?? [], entries: 0 }; layers = [...layers, l]; return l; }
  const ly = /^\/rule-layers\/([^/]+)$/.exec(path);
  if (ly && method === "PUT") { layers = layers.map((l) => (l.id === ly[1] ? { ...l, ...(body as Partial<Layer>) } : l)); const l = layers.find((x) => x.id === ly[1]); if (!l) throw nf(); return l; }
  if (ly && method === "DELETE") { layers = layers.filter((x) => x.id !== ly[1]); return { deleted: true }; }
  if (/^\/rules\/[^/]+\/layers\/[^/]+$/.test(path)) return method === "PUT" ? { id: "le-1", field: "BUKRS" } : { deleted: true };
  if (method === "POST" && path === "/rule-packs/export") {
    const file: PackFile = { format: "meridian.rule-pack", version: 1, pack: { id: String(body.pack_id), version: String(body.pack_version), name: String(body.name), layers: (body.layers as string[]) ?? ["global"] }, sections: { layers: [] },
      guard: GUARD, signature: { alg: "Ed25519", signer: "tenant", key_id: KEY } };
    history = { ...history, exports: [{ id: `rx-${history.exports.length + 1}`, pack_id: file.pack.id, pack_version: file.pack.version, name: file.pack.name, layers: file.pack.layers, counts: {}, sha256: "cd".repeat(32), key_id: KEY, created_by_label: "Demo admin", created_at: new Date().toISOString() }, ...history.exports] };
    return file;
  }
  if (method === "POST" && path === "/rule-packs/import") {
    const pack = (body as { pack?: Record<string, unknown> }).pack;
    if (!pack || typeof pack !== "object" || pack.format !== "meridian.rule-pack") throw bad("This is not a rule pack file.");
    const c = check(pack);
    if (query.dry_run === false || query.dry_run === "false") {
      if (!c.verified) throw Object.assign(new Error("An unverified pack cannot be applied."), { status: 403, response: { status: 403, data: { detail: { detail: "An unverified pack cannot be applied.", verdict: { verified: false } } } } });
      history = { ...history, imports: [{ id: `ri-${history.imports.length + 1}`, pack_id: c.pack?.id ?? "", pack_version: c.pack?.version ?? "", name: c.pack?.name ?? "", sha256: "ef".repeat(32), signer: c.signer, key_id: c.key_id, verified: true, imported_by_label: "Demo admin", created_at: new Date().toISOString() }, ...history.imports] };
      return { dry_run: false, applied: { entries: { added: c.diff.totals.add, changed: c.diff.totals.change, skipped: 0, reviews: 2 } }, reviews: [{ key: "entries:region:EMEA:FI021", review: "gr-90" }, { key: "entries:country:ZA:FI021", review: "gr-91" }], unknown_rules: [], refused: [], conflicts: c.diff.conflicts, verified: true, signer: c.signer, key_id: c.key_id, sha256: "ef".repeat(32), diff: c.diff.totals } satisfies PackApplied;
    }
    return c;
  }
  if (method === "POST" && path === "/rule-packs/keys") { const k = { id: `tk-${trusted.length + 1}`, key_id: String(body.key_id), label: String(body.label), created_at: new Date().toISOString(), added_by_label: "Demo admin" }; trusted = [...trusted, k]; return k; }
  if (method === "DELETE" && /^\/rule-packs\/keys\/[^/]+$/.test(path)) { trusted = trusted.filter((k) => `/rule-packs/keys/${k.key_id}` !== path); return { deleted: true }; }
  return NONE_RULE_PACKS;
}
