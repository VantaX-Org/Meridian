/** Layer and rule pack fixtures, shaped like api/routes/rule_packs.py (Wave 5 spec 9.5). A file named `tampered` in its pack name fails verification. */
import type { Layer, PackApplied, PackCheck, PackFile, PackHistory, PackKeys, Override, RuleLayers } from "../rule-packs";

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
  history = { exports: [{ id: "rx-1", pack_id: "finance-core", pack_version: "2", name: "Finance core", sha256: "ab".repeat(32), key_id: KEY, by_label: "Demo admin", created_at: ago(5) }], imports: [] };
  trusted = [{ id: "tk-1", key_id: "11aa22bb33cc44dd", label: "Group template tenant", created_at: ago(30), added_by_label: "Demo admin" }];
};
resetRulePacksFixture();

const ruleLayers = (rule: string): RuleLayers => (rule === "MM142"
  ? { org_field: null, table: "MARA", global: { enabled: true, severity: "high" }, layers: [] }
  : { org_field: "BUKRS", table: "BSEG", global: { enabled: true, severity: "medium" }, layers: [
    { layer: "region:EMEA", action: "severity", severity: "high", body: null, origin_pack: "finance-core 2", origin_version: "2", changed_locally: false },
    { layer: "country:ZA", action: "disable", severity: null, body: null, origin_pack: "finance-core 2", origin_version: "2", changed_locally: true },
  ] });
const OVERRIDES: Override[] = [
  { rule_id: "FI021", module: "gl_account", layer: "region:EMEA", action: "severity", from: "medium", to: "high", origin_pack: "finance-core 2", changed_locally: false },
  { rule_id: "FI021", module: "gl_account", layer: "country:ZA", action: "disable", from: "high", to: null, origin_pack: "finance-core 2", changed_locally: true },
];
const check = (file: Record<string, unknown>): PackCheck => {
  const pack = (file.pack ?? {}) as { id?: string; name?: string; version?: string };
  const sig = file.signature as { signer?: string; key_id?: string } | null;
  const tampered = /tampered/i.test(String(pack.name ?? ""));
  const signer = sig?.signer === "vendor" ? "vendor" : sig?.signer === "tenant" ? "tenant" : "none";
  const known = signer === "vendor" || (signer === "tenant" && trusted.some((k) => k.key_id === sig?.key_id));
  const label = trusted.find((k) => k.key_id === sig?.key_id)?.label ?? null;
  return {
    verified: !!sig && known && !tampered, signer, key_id: sig?.key_id ?? null, signer_label: label, tampered,
    reason: !sig ? "The file is not signed." : tampered ? "The file was changed after it was signed." : !known ? "The signing key is not trusted." : null,
    guard: { stripped: [{ rule_id: "MM077", why: "The list of allowed values holds record values." }, { rule_id: "MM081", why: "The list of allowed values holds record values." }], excluded: [] }, unknown_rules: [],
    sections: { layers: { add: 1, change: 0, same: 1, kept: 0 }, toggles: { add: 2, change: 1, same: 0, kept: 3, items: [{ key: "material_master:MM013", state: "conflict", local_changed: true, label: "MM013 is switched off" }, { key: "material_master:MM014", state: "add", label: "MM014 is switched on" }] }, entries: { add: 1, change: 0, same: 0, kept: 0 } },
    totals: { add: 4, change: 1, same: 1, kept: 3 }, pack: { id: pack.id ?? "pack", name: pack.name ?? "Pack", version: pack.version ?? "1" },
  };
};

export function rulePacksRead(path: string, params: Record<string, unknown> = {}): unknown {
  if (path === "/rule-layers") return { enabled: true, layers, unresolved: [] };
  if (path === "/rule-layers/overrides") return { items: OVERRIDES.filter((o) => !params.layer || o.layer === params.layer) };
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
  if (ly && method === "DELETE") { const l = layers.find((x) => x.id === ly[1]); if (l?.entries) throw bad("This layer still has entries."); layers = layers.filter((x) => x.id !== ly[1]); return { ok: true }; }
  if (/^\/rules\/[^/]+\/layers\/[^/]+$/.test(path)) return method === "PUT" ? { layer: path.split("/").pop(), action: body.action, severity: body.severity ?? null, body: body.body ?? null, origin_pack: null, changed_locally: false } : { ok: true };
  if (method === "POST" && path === "/rule-packs/export") {
    const file: PackFile = { format: "meridian.rule-pack", version: 1, pack: { id: String(body.pack_id), version: String(body.pack_version), name: String(body.name), layers: (body.layers as string[]) ?? ["global"] }, sections: { layers: [] },
      guard: { stripped: [{ rule_id: "MM077", why: "The list of allowed values holds record values." }, { rule_id: "MM081", why: "The list of allowed values holds record values." }], excluded: [] }, signature: { alg: "Ed25519", signer: "tenant", key_id: KEY } };
    history = { ...history, exports: [{ id: `rx-${history.exports.length + 1}`, pack_id: file.pack.id, pack_version: file.pack.version, name: file.pack.name, sha256: "cd".repeat(32), key_id: KEY, by_label: "Demo admin", created_at: new Date().toISOString() }, ...history.exports] };
    return file;
  }
  if (method === "POST" && path === "/rule-packs/import") {
    if (!body || typeof body !== "object" || (body as { format?: string }).format !== "meridian.rule-pack") throw bad("This is not a rule pack file.");
    const c = check(body);
    if (query.dry_run === false || query.dry_run === "false") {
      if (!c.verified) throw Object.assign(new Error("An unverified pack cannot be applied."), { status: 403, response: { status: 403, data: { detail: "An unverified pack cannot be applied." } } });
      history = { ...history, imports: [{ id: `ri-${history.imports.length + 1}`, pack_id: c.pack?.id ?? "", pack_version: c.pack?.version ?? "", name: c.pack?.name ?? "", sha256: "ef".repeat(32), signer: c.signer, key_id: c.key_id, verified: true, by_label: "Demo admin", created_at: new Date().toISOString() }, ...history.imports] };
      return { ...c, applied: { add: c.totals.add, change: c.totals.change }, reviews: ["gr-90", "gr-91"] } satisfies PackApplied;
    }
    return c;
  }
  if (method === "POST" && path === "/rule-packs/keys") { const k = { id: `tk-${trusted.length + 1}`, key_id: String(body.public_key).slice(0, 16), label: String(body.label), created_at: new Date().toISOString(), added_by_label: "Demo admin" }; trusted = [...trusted, k]; return k; }
  if (method === "DELETE" && /^\/rule-packs\/keys\/[^/]+$/.test(path)) { trusted = trusted.filter((k) => `/rule-packs/keys/${k.id}` !== path); return { ok: true }; }
  return NONE_RULE_PACKS;
}
