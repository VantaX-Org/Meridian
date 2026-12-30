/** Key forecast fixtures, shaped like api/routes/key_forecasts.py. Running, deciding and agreeing change the fixture. Keys and codes only, never a name. */
import type { Collision, MappingRule, Override, Run, Scenario, ScenarioBody } from "../key-forecast";

export const NONE_KEY_FORECAST = Symbol("not a key forecast path");

const ago = (days: number) => new Date(Date.now() - days * 86_400_000).toISOString();
const SRC = "a1b2c3d4-0001-4000-8000-000000000001";
const TGT = "a1b2c3d4-0002-4000-8000-000000000002";

const RUN: Run = {
  id: "kr-1", scenario_id: "ks-1", status: "done", inputs: null,
  summary: {
    material: { keys: 12000, free: 11000, same_object: 600, different_object: 380, duplicate_of: 20, range_state: { fits_external: 0, in_internal_issued: 0, in_internal_ahead: 90, outside_all: 40, unchecked_by_config: 0, unresolved: 0 }, needs_decision: 31, base_unit_differs: 7 },
    customer: { keys: 3000, free: 2900, same_object: 60, different_object: 40, duplicate_of: 0, range_state: { fits_external: 0, in_internal_issued: 0, in_internal_ahead: 12, outside_all: 0, unchecked_by_config: 0, unresolved: 0 }, needs_decision: 4 },
  },
  ranges: [
      { object: "material", NRRANGENR: "01", EXTERNIND: null, FROMNUMBER: "000000000000000001", TONUMBER: "000000000099999999", issued_to: "000000000000090250", left: 9_909_749, rate: 420, rate_basis: "created_dates", months_left: 23594, incoming: 380, left_after: 9_909_369, months_left_after: 23593, overlaps: [{ source_system_id: SRC, source_range: "01", source_extern: false, source_issued_to: 41000, target_issued_to: 90250, from: 1, to: 50000 }] },
      { object: "customer", NRRANGENR: "02", EXTERNIND: null, FROMNUMBER: "0000300000", TONUMBER: "0000309999", issued_to: "0000309420", left: 579, rate: 40, rate_basis: "nriv_delta", months_left: 14, incoming: 200, left_after: 379, months_left_after: 9, overlaps: [] },
      { object: "customer", NRRANGENR: "XX", EXTERNIND: "X", FROMNUMBER: "0000500000", TONUMBER: "0000599999", issued_to: "0000500000", left: 99999, rate: null, rate_basis: null, months_left: null, incoming: 0, left_after: null, months_left_after: null, overlaps: [] },
  ],
  segments: { objects: { [`material:${SRC}`]: { tables: [{ table: "MARC", both: 4200, source_only: 800, target_only: 5000, fields: [{ field: "MARC.DISMM", differing: 310 }, { field: "MARC.EKGRP", differing: 120 }], comparable: true, reason: null }, { table: "MBEW", both: 0, source_only: 0, target_only: 0, fields: [], comparable: false, reason: "The plants are valued in different company codes, so valuation data is not compared." }] } } },
  coverage: { tables_missing: [], ranges_unresolved: [{ object: "material", system_id: SRC, group_value: "ZRAW" }], identity_fields_missing: [], range_exhausted: [], nriv_not_read: [], fuzzy_not_scored: 4, fuzzy_unavailable: 0 },
  result_sha256: "ab12cd34ef56".padEnd(64, "0"), error: null, requested_by_label: "Demo steward", created_at: ago(2), finished_at: ago(2),
};
const seedScenarios = (): Scenario[] => [
  { id: "ks-1", name: "Plant merge wave 1", kind: "system", status: "forecast", target: { system_id: TGT, version_id: null, org: null }, sources: [{ system_id: SRC }], objects: ["material", "customer"], agreed_by_label: null, agreed_at: null, created_at: ago(5), updated_at: ago(5), latest_run: RUN },
  { id: "ks-2", name: "Company code 2000 into 1000", kind: "company_code", status: "draft", target: { system_id: TGT, version_id: null, org: "1000" }, sources: [{ system_id: TGT, org: ["2000"] }], objects: ["customer", "vendor"], agreed_by_label: null, agreed_at: null, created_at: ago(1), updated_at: ago(1), latest_run: null },
];
const coll = (key: string, o: Partial<Collision>): Collision => ({ source_system_id: SRC, source_key: key, group_value: "ROH", class: "different_object", target_key: key, evidence: "identity_fields", fields_compared: 4, fields_equal: 1, range_state: "in_internal_issued", reached_in_months: null, strategy: "offset", proposed_target_key: `1${key}`, needs_decision: false, override: null, ...o });
const seedCollisions = (): Collision[] => [
  coll("100200", { class: "same_object", evidence: "golden_cluster", fields_equal: 4, strategy: "keep", proposed_target_key: "100200" }),
  coll("100201", {}),
  coll("100202", { evidence: "pair_constraint", fields_compared: null, fields_equal: null }),
  coll("100206", { class: "same_object", evidence: "fuzzy_score", score: 0.93, fields_compared: null, fields_equal: null, strategy: "keep", proposed_target_key: "100206" }),
  coll("100203", { class: "different_object", evidence: "none", fields_compared: 1, fields_equal: 1, needs_decision: true, proposed_target_key: null, strategy: null }),
  coll("100204", { class: "free", target_key: null, evidence: "none", range_state: "in_internal_ahead", reached_in_months: 18, strategy: "keep", proposed_target_key: "100204" }),
  coll("100205", { class: "duplicate_of", target_key: "100999", evidence: "match_score", fields_compared: null, fields_equal: null, strategy: null, proposed_target_key: "100999" }),
];
const seedRules = (): MappingRule[] => [
  { id: "mr-1", object: "material", source_system_id: SRC, group_value: "ROH", strategy: "offset", params: { offset: 1000000 }, basis: { records: 6000, collisions: 380 }, status: "proposed", proposed_by_label: "system", decided_by_label: null },
  { id: "mr-2", object: "customer", source_system_id: SRC, group_value: "", strategy: "external_range", params: { range: "XX" }, basis: { records: 3000, collisions: 40 }, status: "confirmed", proposed_by_label: "system", decided_by_label: "Aisha Dlamini" },
  { id: "mr-3", object: "material", source_system_id: SRC, group_value: "HAWA", strategy: "keep", params: {}, basis: { records: 900, collisions: 0 }, status: "proposed", proposed_by_label: "system", decided_by_label: null },
];
const seedOverrides = (): Override[] => [
  { id: "mo-1", object: "material", source_system_id: SRC, source_key: "100205", action: "map_to_existing", target_key: "100999", origin: "forecast", status: "proposed", note: null, decided_by_label: null },
];

let scenarios = seedScenarios();
let rules = seedRules();
let overrides = seedOverrides();
let collisions = seedCollisions();
export const resetKeyForecastFixture = () => { scenarios = seedScenarios(); rules = seedRules(); overrides = seedOverrides(); collisions = seedCollisions(); };

const notFound = () => Object.assign(new Error("not_found"), { status: 404, response: { status: 404, data: { detail: "not_found" } } });
const find = (id: string) => scenarios.find((s) => s.id === id) ?? (() => { throw notFound(); })();

export function keyForecastRead(path: string, params: Record<string, unknown> = {}): unknown {
  if (path === "/key-forecasts/scenarios") return { items: scenarios };
  if (path === "/key-forecasts/merge-impact") return params.merged === "100203" ? { cross_system: false, scenarios: [] } : { cross_system: true, scenarios: [{ id: "ks-1", name: "Plant merge wave 1", source_key: String(params.merged), target_key: String(params.survivor) }] };
  const sc = /^\/key-forecasts\/scenarios\/([^/]+)$/.exec(path);
  if (sc) return find(decodeURIComponent(sc[1]));
  const sr = /^\/key-forecasts\/scenarios\/([^/]+)\/rules$/.exec(path);
  if (sr) return { items: rules };
  const so = /^\/key-forecasts\/scenarios\/([^/]+)\/overrides$/.exec(path);
  if (so) return { items: overrides.filter((o) => !params.object || o.object === params.object), next: null };
  const run = /^\/key-forecasts\/runs\/([^/]+)$/.exec(path);
  if (run) return RUN;
  const col = /^\/key-forecasts\/runs\/([^/]+)\/collisions$/.exec(path);
  if (col) {
    const items = collisions.filter((c) => (!params.class || c.class === params.class) && (params.needs_decision !== true || c.needs_decision));
    return { items: items.map((c) => ({ ...c, override: overrides.find((o) => o.source_key === c.source_key) ?? c.override })), next: null };
  }
  const seg = /^\/key-forecasts\/runs\/([^/]+)\/segments$/.exec(path);
  if (seg) return { tables: Object.values(RUN.segments?.objects ?? {}).flatMap((o) => o.tables), items: [{ source_system_id: SRC, key: ["100200"], side: "both", fields_differing: 0 }], next: null };
  return NONE_KEY_FORECAST;
}

export function keyForecastWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  if (method === "POST" && path === "/key-forecasts/scenarios") {
    const b = body as unknown as ScenarioBody;
    const s: Scenario = { id: `ks-${scenarios.length + 1}`, name: b.name, kind: b.kind, status: "draft", target: { system_id: b.target.system_id, version_id: null, org: b.target.org ?? null }, sources: b.sources, objects: b.objects, agreed_by_label: null, agreed_at: null, created_at: new Date().toISOString(), updated_at: new Date().toISOString(), latest_run: null };
    scenarios = [...scenarios, s];
    return s;
  }
  const act = /^\/key-forecasts\/scenarios\/([^/]+)\/(run|validate|agree)$/.exec(path);
  if (method === "POST" && act) {
    const s = find(decodeURIComponent(act[1]));
    if (act[2] === "run") { scenarios = scenarios.map((x) => (x === s ? { ...x, status: "forecast", latest_run: { ...RUN, scenario_id: s.id } } : x)); return { run_id: "kr-1", job_id: "job-forecast" }; }
    if (act[2] === "validate") {
      const open = rules.filter((r) => r.status !== "confirmed").length;
      return open ? { ok: false, violations: [{ code: "group_without_rule", count: open, examples: ["material:ROH"] }] } : { ok: true, violations: [] };
    }
    const open = rules.filter((r) => r.status !== "confirmed").length;
    if (open) throw Object.assign(new Error("not_valid"), { status: 409, response: { status: 409, data: { detail: { violations: [{ code: "group_without_rule", count: open, examples: ["material:ROH"] }] } } } });
    const done = { ...s, status: "agreed" as const, agreed_by_label: "Demo steward", agreed_at: new Date().toISOString() };
    scenarios = scenarios.map((x) => (x === s ? done : x));
    return done;
  }
  if (method === "PUT" && /\/rules$/.test(path)) {
    const r: MappingRule = { id: `mr-${rules.length + 1}`, object: String(body.object), source_system_id: String(body.source_system_id), group_value: String(body.group_value ?? ""), strategy: body.strategy as MappingRule["strategy"], params: (body.params as Record<string, unknown>) ?? {}, basis: null, status: "proposed", proposed_by_label: "Demo steward", decided_by_label: null };
    rules = [...rules.filter((x) => !(x.object === r.object && x.group_value === r.group_value && x.source_system_id === r.source_system_id)), r];
    return r;
  }
  if (method === "PUT" && /^\/key-forecasts\/scenarios\/[^/]+\/overrides$/.test(path)) {
    const o: Override = { id: `mo-${overrides.length + 1}`, object: String(body.object), source_system_id: String(body.source_system_id), source_key: String(body.source_key), action: body.action as Override["action"], target_key: (body.target_key as string | undefined) ?? null, origin: "steward", status: "proposed", note: (body.note as string | undefined) ?? null, decided_by_label: null };
    overrides = [...overrides.filter((x) => x.source_key !== o.source_key), o];
    return o;
  }
  const dec = /^\/key-forecasts\/(rules|overrides)\/decide$/.exec(path);
  if (method === "POST" && dec) {
    const ids = new Set((body.ids as string[]) ?? []);
    const status = body.decision === "confirm" ? "confirmed" : "rejected";
    let updated = 0;
    const apply = <T extends { id: string; status: string; decided_by_label: string | null }>(l: T[]) => l.map((x) => { if (!ids.has(x.id)) return x; updated += 1; return { ...x, status, decided_by_label: "Aisha Dlamini" }; });
    if (dec[1] === "rules") rules = apply(rules) as MappingRule[]; else overrides = apply(overrides) as Override[];
    return { updated, skipped: [] };
  }
  const patch = /^\/key-forecasts\/scenarios\/([^/]+)$/.exec(path);
  if (method === "PATCH" && patch) { const s = { ...find(decodeURIComponent(patch[1])), ...(body as Partial<Scenario>) }; scenarios = scenarios.map((x) => (x.id === s.id ? s : x)); return s; }
  return NONE_KEY_FORECAST;
}

export function keyForecastDownload(path: string): { name: string; text: string } | undefined {
  return /^\/key-forecasts\/scenarios\/[^/]+\/mapping$/.test(path) ? { name: "key-mapping.csv", text: "source_system_id,source_key,target_key,basis\n" } : undefined;
}
