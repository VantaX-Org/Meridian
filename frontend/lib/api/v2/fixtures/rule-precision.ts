/** Rule precision and review queue fixtures, shaped like api/routes/rule_precision.py. Agreeing a floor, confirming, restoring and judging change the fixture. */
import type { Demotion, PrecisionPolicy, QueueItem, RulePrecision } from "../rule-precision";

export const NONE_RULE_PRECISION = Symbol("not a rule precision path");

const ago = (days: number) => new Date(Date.now() - days * 86_400_000).toISOString();
const rule = (check_id: string, module: string, o: Partial<RulePrecision>): RulePrecision => ({
  check_id, module, severity: "high", message: "Rule message", revision: 2, rule_hash: "9f2c41d0", real: 0, reject: 0, queue_real: 0, n_eff: 0, actors: 0,
  precision: null, wilson_low: null, wilson_high: null, rated: false, state: "unrated", open_undecided: 0, has_tuning_proposal: false, computed_at: ago(1), ...o,
});
const seedRules = (): RulePrecision[] => [
  rule("MM-BUOM-001", "material_master", { message: "Base unit of measure is not in the allowed list", real: 46, reject: 4, n_eff: 50, actors: 3, precision: 0.92, wilson_low: 0.81, wilson_high: 0.97, rated: true, state: "measured", open_undecided: 2 }),
  rule("BP-ADDR-004", "business_partner", { message: "Region does not match the postal code", real: 9, reject: 31, n_eff: 40, actors: 4, precision: 0.225, wilson_low: 0.12, wilson_high: 0.38, rated: true, state: "proposed", open_undecided: 6, has_tuning_proposal: true }),
  rule("MM-GRP-002", "material_master", { message: "Material group is blank", real: 12, reject: 28, n_eff: 40, actors: 3, precision: 0.3, wilson_low: 0.18, wilson_high: 0.45, rated: true, state: "advisory" }),
  rule("AP-TAX-003", "accounts_payable", { message: "Tax number is missing", severity: "critical", real: 5, reject: 30, n_eff: 35, actors: 3, precision: 0.14, wilson_low: 0.06, wilson_high: 0.28, rated: true, state: "proposed" }),
  rule("SD-CRD-001", "sd_customer_master", { message: "Credit limit is zero", real: 3, reject: 1, n_eff: 4, actors: 1, open_undecided: 12, state: "unrated" }),
  rule("MM-DESC-007", "material_master", { message: "Description is longer than the field", real: 20, reject: 18, n_eff: 38, actors: 3, precision: 0.53, wilson_low: 0.37, wilson_high: 0.68, rated: true, state: "shadow" }),
];
const demos = (): Demotion[] => [
  { id: "dm-1", check_id: "BP-ADDR-004", state: "proposed", restore_reason: null, floor: 0.8, precision: 0.225, wilson_low: 0.12, wilson_high: 0.38, n_eff: 40, actors: 4, proposed_because: "interval_below_floor", decided_by_label: null, note: null, created_at: ago(2), ended_at: null },
  { id: "dm-2", check_id: "MM-GRP-002", state: "advisory", restore_reason: null, floor: 0.8, precision: 0.3, wilson_low: 0.18, wilson_high: 0.45, n_eff: 40, actors: 3, proposed_because: "interval_below_floor", decided_by_label: "Aisha Dlamini", note: null, created_at: ago(9), ended_at: null },
  { id: "dm-3", check_id: "AP-TAX-003", state: "proposed", restore_reason: null, floor: 0.8, precision: 0.14, wilson_low: 0.06, wilson_high: 0.28, n_eff: 35, actors: 3, proposed_because: "interval_below_floor", decided_by_label: null, note: null, created_at: ago(1), ended_at: null },
  { id: "dm-4", check_id: "MM-DESC-007", state: "shadow", restore_reason: null, floor: 0.8, precision: 0.53, wilson_low: 0.37, wilson_high: 0.68, n_eff: 38, actors: 3, proposed_because: "interval_below_floor", decided_by_label: null, note: null, created_at: ago(1), ended_at: null },
];
const POLICY_OPEN: PrecisionPolicy = { floor: null, min_decisions: 30, confidence: 0.95, min_actors: 2, bulk_cap: 200, agreed_by_label: null, agreed_at: null, suggested_floor: 0.8, target: 0.9 };

const seedQueue = (): QueueItem[] => [
  { id: "q-1", issue_id: "is-11", check_id: "SD-CRD-001", rule_message: "Credit limit is zero", module: "sd_customer_master", record_key: "KUNNR=0000400011", stratum: "KNKK:ZAF", reason: "unrated", field_values: { "KNKK.KLIMK": "0" }, assigned_to: null, created_at: ago(1) },
  { id: "q-2", issue_id: "is-12", check_id: "SD-CRD-001", rule_message: "Credit limit is zero", module: "sd_customer_master", record_key: "KUNNR=0000400012", stratum: "KNKK:ZAF", reason: "unrated", field_values: { "KNKK.KLIMK": "0" }, assigned_to: "me", created_at: ago(1) },
  { id: "q-3", issue_id: "is-13", check_id: "MM-DESC-007", rule_message: "Description is longer than the field", module: "material_master", record_key: "MATNR=100331", stratum: "ROH", reason: "near_floor", field_values: { "MAKT.MAKTX": "HEX BOLT M8 X 40 GALVANISED CLASS 8.8" }, assigned_to: null, created_at: ago(2) },
  { id: "q-4", issue_id: "is-14", check_id: "MM-GRP-002", rule_message: "Material group is blank", module: "material_master", record_key: "MATNR=100332", stratum: "HAWA", reason: "recheck", field_values: { "MARA.MATKL": null }, assigned_to: null, created_at: ago(2) },
];

let rules = seedRules();
let demotions = demos();
let policy: PrecisionPolicy = { ...POLICY_OPEN };
const queue = seedQueue();
let done = new Set<string>();
export const resetRulePrecisionFixture = () => { rules = seedRules(); demotions = demos(); policy = { ...POLICY_OPEN }; done = new Set(); };

const mode = () => (policy.floor == null ? "shadow" as const : "on" as const);
const summary = () => {
  const p = queue.filter((q) => !done.has(q.id));
  const by = { unrated: 0, near_floor: 0, stratum: 0, recheck: 0 };
  p.forEach((q) => { by[q.reason] += 1; });
  return { pending: p.length, mine: p.filter((q) => q.assigned_to === "me").length, rules: new Set(p.map((q) => q.check_id)).size, by_reason: by };
};

export function rulePrecisionRead(path: string, params: Record<string, unknown> = {}): unknown {
  if (path === "/rule-precision/policy") return policy;
  if (path === "/rule-precision") {
    const items = rules.filter((r) => (!params.state || r.state === params.state) && (!params.module || r.module === params.module));
    return { policy, mode: mode(), items, next: null };
  }
  const one = /^\/rule-precision\/([^/]+)$/.exec(path);
  if (one) {
    const id = decodeURIComponent(one[1]);
    const rule = rules.find((r) => r.check_id === id);
    if (!rule) throw Object.assign(new Error("not_found"), { status: 404, response: { status: 404, data: { detail: "not_found" } } });
    return {
      rule,
      revisions: [
        { revision: 2, rule_hash: rule.rule_hash, source: "tenant_version", tenant_version: 3, first_seen_at: ago(20), real: rule.real, reject: rule.reject, precision: rule.precision },
        { revision: 1, rule_hash: "11aa22bb", source: "library", tenant_version: null, first_seen_at: ago(80), real: 4, reject: 2, precision: 0.67 },
      ],
      demotions: demotions.filter((d) => d.check_id === id),
    };
  }
  if (path === "/review-queue/summary") return summary();
  if (path === "/review-queue") {
    const items = queue.filter((q) => done.has(q.id) === (String(params.status ?? "pending") !== "pending") && (!params.check_id || q.check_id === params.check_id) && (params.mine !== true || q.assigned_to === "me"));
    return { items, next: null, total: items.length };
  }
  return NONE_RULE_PRECISION;
}

export function rulePrecisionWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  if (method === "PUT" && path === "/rule-precision/policy") {
    policy = { ...policy, ...(body as Partial<PrecisionPolicy>), agreed_by_label: "Demo steward", agreed_at: new Date().toISOString() };
    return policy;
  }
  if (method === "POST" && path === "/rule-precision/recompute") return { job_id: "job-precision" };
  const d = /^\/rule-demotions\/([^/]+)\/(confirm|restore|dismiss)$/.exec(path);
  if (method === "POST" && d) {
    const cur = demotions.find((x) => x.id === decodeURIComponent(d[1]));
    if (!cur) throw Object.assign(new Error("not_found"), { status: 404 });
    const from = d[2] === "confirm" ? ["proposed"] : d[2] === "restore" ? ["advisory"] : ["proposed", "shadow"];
    if (!from.includes(cur.state)) throw Object.assign(new Error("conflict"), { status: 409, response: { status: 409, data: { detail: "conflict" } } });
    const state = d[2] === "confirm" ? "advisory" : d[2] === "restore" ? "restored" : "dismissed";
    const next = { ...cur, state, note: (body.note as string | undefined) ?? cur.note, decided_by_label: "Demo steward", ended_at: state === "advisory" ? null : new Date().toISOString() } as Demotion;
    demotions = demotions.map((x) => (x === cur ? next : x));
    rules = rules.map((r) => (r.check_id === cur.check_id ? { ...r, state: state === "advisory" ? "advisory" : "measured" } : r));
    return next;
  }
  if (method === "POST" && path === "/review-queue/verdict") {
    const ids = new Set((body.ids as string[]) ?? []);
    let updated = 0;
    queue.forEach((q) => { if (ids.has(q.id) && !done.has(q.id)) { updated += 1; done.add(q.id); } });
    return { updated, skipped: [] };
  }
  return NONE_RULE_PRECISION;
}
