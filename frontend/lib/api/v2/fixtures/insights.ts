/**
 * Cost and causes fixture, shaped like api/routes/insights.py: priced SAP features at risk, money already lost in
 * posted documents, failing rules grouped by field, and twelve weekly runs of the score. Other /insights paths
 * (readiness, feedback) stay with the object fixture.
 */
export const NONE_INSIGHTS = Symbol("not a cost and causes path");

/** Meridian's own Aletheia engine (api/routes/aletheia_engine.py): live, running unlicensed, still learning. */
const engineStatus = {
  configured: true, live: true, token_set: true, tenant: "meridian", version: "1.8.0", build: "fd10775", contract: "1.8.0",
  features: { standing: false, foresight: false, to_learn: false, teach: false, record: false, calibration: false, model_proposals: false },
  licence: { valid: false, licensed: false, reason: "no license key", deployment: "meridian", expires: null, max_tenants: null },
  usage: { counters: { learn: 14, ingest: 0 }, events: 14, first_seen: "2026-08-10T08:00:00Z", last_seen: "2026-08-24T08:00:00Z" },
};
const engineDrivers = {
  lineage: "a1b2c3d4-0001-4000-8000-000000000001",
  labels: { composite: "Composite data quality score", failing_rules: "Failing rules", affected_records: "Records with a finding", critical: "Critical findings", high: "High-severity failing rules", blockers: "Migration blockers", auto_fixable_pct: "Records with a suggested fix (%)" },
  available: true,
  runs: 12,
  ranges: [
    { metric: "composite", mean: 84.1, low: 81.6, high: 86.6, n: 12, latest: 87.4, outside: true },
    { metric: "failing_rules", mean: 31.5, low: 27.2, high: 35.8, n: 12, latest: 29, outside: false },
    { metric: "dimension:completeness", mean: 88.2, low: 86.1, high: 90.3, n: 12, latest: 89.6, outside: false },
  ],
  links: [
    { source: "failing_rules", target: "composite", lag: 1, correlation: -0.82 },
    { source: "dimension:completeness", target: "composite", lag: 0, correlation: 0.71 },
  ],
};

/** Foresight (GET /aletheia/foresight): twelve weekly runs climbing toward the 90 target, one run the engine did not expect. */
const foresightRuns = Array.from({ length: 12 }, (_, i) => ({
  version_id: `v-${i + 1}`, label: `Run ${i + 1}`,
  run_at: new Date(Date.UTC(2026, 7, 24 + i * 7, 8)).toISOString(), composite: [78.2, 79.0, 79.6, 80.9, 81.4, 82.8, 83.1, 84.0, 85.2, 85.9, 86.7, 87.4][i],
}));
const foresight = {
  lineage: engineDrivers.lineage, labels: engineDrivers.labels, target: 90, target_source: "tenant", runs: foresightRuns,
  projection: {
    available: true, latest: 87.4, slope_per_30d: 3.89,
    next: { date: "2026-08-31", point: 88.4, low: 87.6, high: 89.2 },
    go_live: { status: "projected", projected: "2026-09-13", earliest: "2026-09-05", latest: "2026-09-24" },
    band: [
      { date: "2026-08-28", point: 88.1, low: 87.3, high: 88.9 }, { date: "2026-09-01", point: 88.6, low: 87.8, high: 89.4 },
      { date: "2026-09-05", point: 89.1, low: 88.2, high: 90.0 }, { date: "2026-09-09", point: 89.6, low: 88.6, high: 90.6 },
      { date: "2026-09-13", point: 90.1, low: 89.0, high: 91.2 }, { date: "2026-09-17", point: 90.6, low: 89.4, high: 91.8 },
      { date: "2026-09-21", point: 91.1, low: 89.8, high: 92.4 }, { date: "2026-09-25", point: 91.6, low: 90.1, high: 93.1 },
    ],
    evidence: { inputs: ["Composite score of 12 runs"], method: "Least-squares line through the composite score of each run against calendar days, with a 95% prediction interval from the fit residuals.", confidence: 82, runs: 12, first_run: foresightRuns[0].run_at, last_run: foresightRuns[11].run_at },
  },
  engine: {
    available: true, reason: null,
    normal: { mean: 84.1, low: 81.6, high: 86.6, n: 12, latest: 87.4, outside: true },
    surprises: [
      { metric: "failing_rules", version_id: "v-6", label: "Run 6", run_at: foresightRuns[5].run_at, expected: 34.0, observed: 22.0, z: 4.8, severity: "high" },
      { metric: "dimension:completeness", version_id: "v-9", label: "Run 9", run_at: foresightRuns[8].run_at, expected: 87.1, observed: 90.4, z: 2.9, severity: "medium" },
    ],
    methodology: ["Spiking encoder over the run-level measures", "JEPA latent dynamics predicts the next run", "Surprise is scored against the median with robust deviations"],
    evidence: { inputs: ["9 run-level measures over 12 runs (scores and counts only, no record values)"], method: "Aletheia world model: spiking encoder plus JEPA latent dynamics, surprise above 2.5 robust deviations.", confidence: null },
  },
};

/** Reason (GET /aletheia/reason): two runs that fell out of line, and the rule and dimension that moved with the score. */
const reason = {
  lineage: engineDrivers.lineage, labels: engineDrivers.labels, runs: foresightRuns,
  deterministic: {
    available: true, reason: null,
    anomalies: [
      { metric: "failing_rules", version_id: "v-6", label: "Run 6", run_at: foresightRuns[5].run_at, expected: 34.0, observed: 22.0, z: -4.8, severity: "medium" },
      { metric: "dimension:completeness", version_id: "v-9", label: "Run 9", run_at: foresightRuns[8].run_at, expected: 87.1, observed: 80.4, z: -3.9, severity: "high" },
    ],
    risks: [
      { kind: "rule", driver: "MM-PLANT-001", name: "Plant is missing on the material", change: 41, effect: -1.9, confidence: 76 },
      { kind: "dimension", driver: "completeness", name: "completeness", change: -2.4, effect: -1.6, confidence: 64 },
    ],
    anomaly_evidence: { inputs: ["9 run-level measures and failure counts of 14 rules over 12 runs (scores and counts only, no record values)"], method: "Each run-level measure is compared with the runs before it: z = (observed - mean of earlier runs) / standard deviation of earlier runs, flagged at |z| of 2.5 or more.", confidence: null, runs: 12, first_run: foresightRuns[0].run_at, last_run: foresightRuns[11].run_at },
    risk_evidence: { inputs: ["9 run-level measures and failure counts of 14 rules over 12 runs (scores and counts only, no record values)"], method: "Least-squares slope of the composite on each rule's affected-record count, times its latest change; dimensions against the mean of earlier runs.", confidence: 76, runs: 12, first_run: foresightRuns[0].run_at, last_run: foresightRuns[11].run_at },
  },
  engine: { available: false, reason: "not_configured", anomalies: [], risks: [], evidence: { inputs: ["9 run-level measures and failure counts of 14 rules over 12 runs (scores and counts only, no record values)"], method: "Aletheia dynamic reasoning over one snapshot of run-level aggregates.", confidence: null } },
};

/** Sentinel (GET /aletheia/sentinel): the spiking layer senses the latest run is new, the failing-rule count jumped. */
const sentinelMeasures = "9 run-level measures of material_master over 12 runs (scores and counts only, no record values)";
const sentinelSpan = { runs: 12, first_run: foresightRuns[0].run_at, last_run: foresightRuns[11].run_at };
const sentinel = (module: string) => ({
  lineage: engineDrivers.lineage, labels: engineDrivers.labels, module,
  latest: { version_id: "v-12", label: "Run 12", run_at: foresightRuns[11].run_at },
  verdict: "novel",
  basis: [{ metric: "failing_rules", expected: 30.0, observed: 41.0, z: 3.6 }],
  runs: foresightRuns,
  novelty: {
    available: true, reason: null,
    surprises: [{ metric: "failing_rules", version_id: "v-12", label: "Run 12", run_at: foresightRuns[11].run_at, expected: 30.0, observed: 41.0, z: 3.6, severity: "high" }],
    methodology: ["Spiking cortical-column encoder over each run's measures", "JEPA latent dynamics predict the next run", "Surprise above 2.5 robust deviations is flagged"],
    evidence: { inputs: [sentinelMeasures], method: "Aletheia world model: a spiking cortical-column encoder plus JEPA latent dynamics trained on this object's run trend; a run is novel when its surprise is more than 2.5 robust deviations above the median. The spiking network senses novelty, it does not answer why.", confidence: null, ...sentinelSpan },
  },
  drift: {
    available: true, reason: null,
    ranges: [
      { metric: "failing_rules", mean: 30.4, low: 25.1, high: 35.7, n: 12, latest: 41, outside: true },
      { metric: "composite", mean: 83.0, low: 77.4, high: 88.6, n: 12, latest: 87.4, outside: false },
    ],
    evidence: { inputs: [sentinelMeasures], method: "Aletheia learned normal range per measure (POST /learn): the mean plus or minus two standard deviations over this object's runs; a measure whose latest value falls outside its range has drifted.", confidence: null, ...sentinelSpan },
  },
  deterministic: {
    available: true, reason: null,
    anomalies: [{ metric: "failing_rules", version_id: "v-12", label: "Run 12", run_at: foresightRuns[11].run_at, expected: 30.0, observed: 41.0, z: 3.1, severity: "high" }],
    evidence: { inputs: [sentinelMeasures], method: "Each run-level measure is compared with the runs before it: z = (observed - mean of earlier runs) / standard deviation of earlier runs, flagged at |z| of 2.5 or more.", confidence: null, ...sentinelSpan },
  },
});

const impact = [
  { feature: "Automatic payment run", l1: "procure_to_pay", status: "blocked", record_count: 1_412, value_per_record: 850, value_at_risk: 1_200_200, causing_rules: ["MM035", { check_id: "MM142", severity: "critical" }] },
  { feature: "MRP planning run", l1: "plan_to_produce", status: "degraded", record_count: 2_904, value_per_record: 320, value_at_risk: 929_280, causing_rules: ["MM003"] },
  { feature: "Credit management", l1: "order_to_cash", status: "degraded", record_count: 428, value_per_record: 1_100, value_at_risk: 470_800, causing_rules: ["MM007"] },
];

const proven = [
  { metric: "late_po", label: "Late POs (lead-time / info-record defects)", amount: 2_840_000, currency: "ZAR", by_currency: { ZAR: 2_840_000 }, documents: 1_206, check_ids: ["MM003", "MM035"], l1: "procure_to_pay" },
  { metric: "duplicate_payment", label: "Duplicate vendor payments", amount: 412_500, currency: "ZAR", by_currency: { ZAR: 412_500 }, documents: 37, check_ids: ["MM142"], l1: "procure_to_pay" },
  { metric: "blocked_sales", label: "Sales orders blocked (customer master)", amount: 0, currency: null, by_currency: { ZAR: 610_000, USD: 18_400 }, documents: 92, check_ids: ["MM007"], l1: "order_to_cash" },
];

const clusters = [
  { key: "material_master:MARC.PLIFZ", kind: "field", module: "material_master", table: "MARC", field: "PLIFZ", rules: ["MM003", "MM035"], dimension: "completeness", severity: "critical", records: 2_904, records_estimated: false, impact: 41.2, auto_fix_pct: 62, origin: { status: "computed", top: "ZMM_MASS_UPLOAD", share: 0.71 }, version_id: "d3229ded-0708-4967-9dfb-1b7f4fada953" },
  { key: "business_partner:KNVV.KLIMK", kind: "field", module: "business_partner", table: "KNVV", field: "KLIMK", rules: ["MM007"], dimension: "validity", severity: "high", records: 428, records_estimated: true, impact: 12.6, auto_fix_pct: null, origin: { status: "not_computed", top: null, share: null } },
  { key: "fi_gl:unattributed", kind: "unattributed", module: "fi_gl", table: null, field: null, rules: ["MM142"], dimension: "uniqueness", severity: "medium", records: 37, records_estimated: false, impact: 3.1, auto_fix_pct: 0, origin: { status: "not_computed", top: null, share: null } },
];

const scores = [81.2, 81.9, 82.4, 82.1, 83.0, 83.8, 84.1, 84.9, 85.3, 85.0, 86.2, 87.4];
const runs = scores.map((composite, i) => {
  const day = new Date(Date.UTC(2026, 9, 30) - (scores.length - 1 - i) * 7 * 86_400_000);
  return {
    version_id: `v-${i + 1}`, label: `Week ${i + 1}`, run_at: day.toISOString(), baseline: i === 0, composite,
    failing_rules: 140 - i * 4, affected_records: 9_800 - i * 310, change: i ? Math.round((composite - scores[i - 1]) * 10) / 10 : null,
    rules_fixed: i ? 6 : null, rules_new: i ? 2 : null,
  };
});

const sums = (key: "amount" | "value_at_risk", rows: { l1: string | null; amount?: number; value_at_risk?: number }[]) => {
  const m = new Map<string, number>();
  for (const r of rows) m.set(r.l1 ?? "unassigned", (m.get(r.l1 ?? "unassigned") ?? 0) + (r[key] ?? 0));
  return [...m].map(([l1, v]) => ({ l1, [key]: v }));
};

/** What Aletheia found (GET /insights/findings): rule texts and fields from checks/rules/ecc/material_master.yaml and
 *  sd_customer_master.yaml. MM168 has match & merge pairs waiting (merge); SDCM001's object has no owner (assign). */
const mmFinding = (check_id: string, name: string, field: string, severity: string, dimension: string, affected: number, impact: number,
  delta: number | null, fix: number | null, spark: (number | null)[], origin: { status: string; top: string | null; share: number | null },
  cost: number | null, confidence: { basis: "precision" | "origin_share"; value: number } | null,
  kind: "tune" | "cleanse" | "open" | "merge" | "assign", { module = "material_master", pairs }: { module?: string; pairs?: number } = {}) => ({
  id: `${module}:${check_id}`, module, version_id: "v-12", check_id, name, field, severity, dimension,
  affected, total: 48_210, impact, delta_affected: delta, auto_fix_pct: fix, spark,
  why: { origin, delta_affected: delta },
  money: { cost_at_risk: cost, currency: "ZAR", features: impact_for(check_id) },
  confidence, action: pairs == null ? { kind } : { kind, pairs },
});
const impact_for = (cid: string) => impact
  .filter((r) => r.causing_rules.some((c) => (typeof c === "string" ? c : c.check_id) === cid))
  .map((r) => ({ feature: r.feature, l1: r.l1, value_at_risk: r.value_at_risk }));
const upload = { status: "computed", top: "ZMM_MASS_UPLOAD", share: 0.71 };
const none = { status: "not_computed", top: null, share: null };
const found = [
  mmFinding("MM003", "Material type is mandatory - determines procurement and storage behaviour", "MARA.MTART", "critical", "completeness",
    2_904, 41.2, 312, 62, [2_120, 2_240, 2_310, 2_402, 2_480, 2_530, 2_592, 2_904], upload, 929_280, { basis: "origin_share", value: 0.71 }, "cleanse"),
  mmFinding("MM035", "Valuation class is mandatory for FI account determination", "MBEW.BKLAS", "critical", "completeness",
    1_412, 28.4, -96, 0, [1_810, 1_760, 1_702, 1_650, 1_580, 1_530, 1_508, 1_412], none, 1_200_200, null, "open"),
  mmFinding("MM228", "Source list is mandatory for the material at the plant, but no source list exists", "MARC.KORDB", "high", "consistency",
    866, 12.9, 14, 0, [null, null, 790, 812, 830, 841, 852, 866], none, null, { basis: "precision", value: 0.6 }, "tune"),
  mmFinding("MM142", "Base unit of measure MEINS must reference a valid entry in T006", "MARA.MEINS", "high", "consistency",
    37, 3.1, null, 0, [37, 37, 37, 37, 37, 37, 37, 37], none, 1_200_200, null, "open"),
  mmFinding("MM168", "Two materials carry the same manufacturer and manufacturer part number (duplicate material)", "MARA.MFRPN", "medium",
    "uniqueness", 28, 2.4, 4, 0, [18, 20, 21, 22, 24, 24, 24, 28], none, null, null, "merge", { pairs: 14 }),
  mmFinding("SDCM001", "Customer number is mandatory - primary key for all SD customer transactions", "KNA1.KUNNR", "critical", "completeness",
    9, 1.8, null, 100, [9, 9, 9, 9, 9, 9, 9, 9], none, null, null, "assign", { module: "sd_customer_master" }),
];
/** Cross-system duplicates: the open pairs the cross-system match found between the connected ECC and S/4 systems
 *  for customers (counts are illustrative, no personal data). */
const across = {
  id: "sd_customer_master:XSYS", module: "sd_customer_master", version_id: "v-12", check_id: "XSYS", name: "", field: null, severity: null,
  dimension: "uniqueness", affected: 37, total: null, impact: 0, delta_affected: null, auto_fix_pct: null, spark: [],
  why: { origin: { status: "not_computed", top: null, share: null }, delta_affected: null },
  money: { cost_at_risk: null, currency: "ZAR", features: [] }, confidence: null,
  action: { kind: "across", pairs: 37, systems: [{ a: "ECC", b: "S/4", pairs: 37 }] },
};
const changes = [{
  module: "material_master", version_id: "v-12", previous_version_id: "v-11", score: 87.4, previous: 86.2, delta: 1.2,
  movers: [{ check_id: "MM003", name: found[0].name, delta_affected: 312 }, { check_id: "MM035", name: found[1].name, delta_affected: -96 },
    { check_id: "MM228", name: found[2].name, delta_affected: 14 }],
}];
const acted: Record<string, unknown>[] = [{
  module: "material_master", check_id: "MM142", name: found[3].name, action: "cleanse", version_id: "v-11", affected_before: 212, score_before: 86.2,
  created_at: "2026-08-07T08:00:00Z", waiting: false, affected_now: 37, score_now: 87.4, reduction: 175, gain: 1.2,
  proven_cost: [{ metric: "duplicate_payment", label: "Duplicate vendor payments", before: 590_000, after: 412_500 }], currency: "ZAR",
}];

export const NONE_INSIGHTS_WRITE = Symbol("not an Aletheia write");

/** Acting on a finding in fixture mode: the baseline is the current run, so the proof waits for the next run. */
export function insightsWrite(method: string, path: string, body: unknown): unknown {
  if (method === "PUT" && path === "/owners") {
    const b = body as { kind: string; ref: string; owner_user_id: string | null; steward_user_id: string | null };
    return { ...b, owner_name: null, steward_name: null, updated_at: "2026-08-16T08:00:00Z" };
  }
  if (method !== "POST") return NONE_INSIGHTS_WRITE;
  if (path === "/aletheia/fact-graph/teach") {
    const b = body as { term: string; attribute: string; forget?: boolean };
    return { lineage: "Meridian's own Aletheia engine sidecar.", available: true, reason: null, withheld: 0, result: { ok: true, term: b.term, attribute: b.attribute, forget: Boolean(b.forget) } };
  }
  if (path === "/remediation/batches") {
    const b = body as { name: string };
    return { id: "batch-aletheia-1", name: b.name, status: "draft", item_count: 0 };
  }
  if (path === "/insights/feedback") {
    const vote = (body as { vote?: string }).vote;
    if (vote !== "up" && vote !== "down") throw Object.assign(new Error("vote must be up or down"), { status: 422, response: { status: 422, data: { detail: "vote must be up or down" } } });
    return { id: "fb-001", status: "recorded" };
  }
  if (path !== "/insights/findings/acted") return NONE_INSIGHTS_WRITE;
  const b = body as { module: string; check_id: string; action: string };
  const f = [across, ...found].find((x) => x.module === b.module && x.check_id === b.check_id);
  const base = { module: b.module, check_id: b.check_id, action: b.action, version_id: "v-12", score_before: 87.4, affected_before: f?.affected ?? null };
  if (!acted.some((a) => a.module === b.module && a.check_id === b.check_id && a.action === b.action && a.version_id === "v-12")) {
    acted.unshift({ ...base, name: f?.name ?? null, created_at: "2026-08-16T08:00:00Z", waiting: true, affected_now: null, score_now: null, reduction: null, gain: null, proven_cost: null, currency: "ZAR" });
  }
  return base;
}

/** Aletheia cleaning plan (GET /aletheia/cleaning-plan), built by api/services/aletheia_cleaning.py on real material rules with synthetic counts. */
const cleaningPlan = {"version_id": "v-12", "run_label": "Run 12", "module": "material_master", "items": [{"rule": "MM003", "message": "Material type is mandatory - determines procurement and storage behaviour", "field": "MARA.MTART", "field_label": "MARA.MTART (Material type)", "severity": "critical", "dimension": "completeness", "check_class": "null_check", "affected": 2904, "total": 48210, "pass_rate": 0.9398, "kind": "fill", "explanation": "2,904 of 48,210 records fail MM003 because the field is empty and the rule makes it mandatory. Of the 44 listed, 44 are blank.", "pattern": {"listed": 44, "blank": 44, "masks": [], "leading_ws": 0, "trailing_ws": 0, "inner_ws": 0, "case": {"upper": 0, "lower": 0, "mixed": 0, "none": 0}}, "suggestion": null}, {"rule": "MM002", "message": "Material number must be 1-40 printable ASCII characters, no lowercase, no leading or trailing space", "field": "MARA.MATNR", "field_label": "MARA.MATNR (Material Number)", "severity": "critical", "dimension": "validity", "check_class": "regex_check", "affected": 184, "total": 48210, "pass_rate": 0.9962, "kind": "auto", "explanation": "184 of 48,210 records fail MM002 because the value does not match the format the rule requires. Of the 60 listed, the most common shape is ~aa-999 (20), 40 carry leading or trailing spaces, 60 are not in upper case.", "pattern": {"listed": 60, "blank": 0, "masks": [{"mask": "~aa-999", "count": 20}, {"mask": "aa-999", "count": 20}, {"mask": "aa-999~", "count": 20}], "leading_ws": 20, "trailing_ws": 20, "inner_ws": 0, "case": {"upper": 0, "lower": 60, "mixed": 0, "none": 0}}, "suggestion": {"value": "strip, upper (confidence medium)", "source": "rule_auto_fix", "covered": 184, "base": 184, "confidence": 60, "evidence": "Rule MM002 carries an automatic fix rated medium; it applies to all 184 failing records and is checked again on the next run."}}, {"rule": "MM006", "message": "Industry sector must be a valid SAP industry code (A, C, M, P, V)", "field": "MARA.MBRSH", "field_label": "MARA.MBRSH (Industry sector)", "severity": "high", "dimension": "validity", "check_class": "domain_value_check", "affected": 58, "total": 48210, "pass_rate": 0.9988, "kind": "auto", "explanation": "58 of 48,210 records fail MM006 because the value is not one of the values the rule allows. Of the 58 listed, the most common shape is A (58).", "pattern": {"listed": 58, "blank": 0, "masks": [{"mask": "A", "count": 58}], "leading_ws": 0, "trailing_ws": 0, "inner_ws": 0, "case": {"upper": 58, "lower": 0, "mixed": 0, "none": 0}}, "suggestion": {"value": "M", "source": "value_fix_map", "covered": 50, "base": 58, "confidence": 86, "evidence": "The rule allows one value; 50 of 58 listed failing values map to it."}}, {"rule": "MM142", "message": "Base unit of measure MEINS must reference a valid entry in T006", "field": "MARA.MEINS", "field_label": "MARA.MEINS (Base Unit of Measure)", "severity": "high", "dimension": "consistency", "check_class": "referential_check", "affected": 37, "total": 48210, "pass_rate": 0.9992, "kind": "auto", "explanation": "37 of 48,210 records fail MM142 because the value does not exist in the table it must point to. Of the 10 listed, the most common shape is AAA (10).", "pattern": {"listed": 10, "blank": 0, "masks": [{"mask": "AAA", "count": 10}], "leading_ws": 0, "trailing_ws": 0, "inner_ws": 0, "case": {"upper": 10, "lower": 0, "mixed": 0, "none": 0}}, "suggestion": {"value": "strip, upper (confidence medium)", "source": "rule_auto_fix", "covered": 37, "base": 37, "confidence": 60, "evidence": "Rule MM142 carries an automatic fix rated medium; it applies to all 37 failing records and is checked again on the next run."}}], "batches": [{"id": "auto:MARA.MATNR", "kind": "auto", "field": "MARA.MATNR", "field_label": "MARA.MATNR (Material Number)", "rules": ["MM002"], "affected": 184, "suggested": 1, "instruction": "Review the suggested value for MARA.MATNR (Material Number) on 184 records (rules MM002), then accept it in one batch. Meridian checks every record again on the next run.", "evidence": "1 rule on MARA.MATNR, 184 failing records in this run."}, {"id": "auto:MARA.MBRSH", "kind": "auto", "field": "MARA.MBRSH", "field_label": "MARA.MBRSH (Industry sector)", "rules": ["MM006"], "affected": 58, "suggested": 1, "instruction": "Review the suggested value for MARA.MBRSH (Industry sector) on 58 records (rules MM006), then accept it in one batch. Meridian checks every record again on the next run.", "evidence": "1 rule on MARA.MBRSH, 58 failing records in this run."}, {"id": "auto:MARA.MEINS", "kind": "auto", "field": "MARA.MEINS", "field_label": "MARA.MEINS (Base Unit of Measure)", "rules": ["MM142"], "affected": 37, "suggested": 1, "instruction": "Review the suggested value for MARA.MEINS (Base Unit of Measure) on 37 records (rules MM142), then accept it in one batch. Meridian checks every record again on the next run.", "evidence": "1 rule on MARA.MEINS, 37 failing records in this run."}, {"id": "fill:MARA.MTART", "kind": "fill", "field": "MARA.MTART", "field_label": "MARA.MTART (Material type)", "rules": ["MM003"], "affected": 2904, "suggested": 0, "instruction": "Fill the mandatory field MARA.MTART (Material type) on 2,904 records (rules MM003). Start with the sheet Required fields missing; it lists the records with the most blanks first.", "evidence": "1 rule on MARA.MTART, 2,904 failing records in this run."}], "changes": {"available": true, "previous": {"version_id": "v-11", "label": "Run 11", "run_at": "2026-08-10T08:00:00Z"}, "new": [{"rule": "MM006", "before": 0, "after": 58}], "resolved": [{"rule": "MM035", "before": 96, "after": 0}], "worse": [{"rule": "MM003", "before": 2530, "after": 2904}], "better": [{"rule": "MM002", "before": 260, "after": 184}], "narrative": "Failing records rose from 2,923 to 3,183 since Run 11. 1 rule now passes. 1 rule fails for the first time. MM003 grew most, from 2,530 to 2,904. MM002 improved most, from 260 to 184."}, "engine": {"available": true, "reason": null, "ranges": [{"rule": "MM003", "mean": 2612.0, "low": 2380.0, "high": 2844.0, "n": 3, "latest": 2904.0, "outside": true}], "runs": 3, "evidence": {"inputs": ["Failure counts of 5 rules over 3 runs of this object (rule ids and counts only, no record values)"], "method": "Aletheia self-learning (POST /learn) of each rule's normal range of failing records; the latest run is flagged when it sits outside.", "confidence": null, "runs": 3, "first_run": "2026-08-03T08:00:00Z", "last_run": "2026-08-17T08:00:00Z"}}};

/** The fact graph (GET /aletheia/fact-graph/*): material and customer runs sent to the sidecar, answers re-checked on the new extract. */
const FG = "Meridian's own Aletheia engine sidecar, filtered to the objects the caller is assigned.";
const factGraph = (result: unknown, withheld = 0) => ({ lineage: FG, available: true, reason: null, withheld, result });
const factRead: Record<string, unknown> = {
  "/aletheia/fact-graph/records": factGraph({
    objects: [
      { tenant_id: "t-1", module: "material_master", version_id: "v-12", records: 48210, total: 48210, run_at: "2026-08-25T06:00:00Z", written_at: "2026-08-25T06:42:00Z" },
      { tenant_id: "t-1", module: "business_partner", version_id: "v-12", records: 18640, total: 18640, run_at: "2026-08-25T06:00:00Z", written_at: "2026-08-25T06:31:00Z" },
    ],
    switched_off: [],
  }),
  "/aletheia/fact-graph/standing": factGraph({
    checked: 3, stands: 1, revised: 1, withdrawn: 1,
    answers: [
      { query: "How many material_master records have no material type?", said_at: "2026-08-18T08:00:00Z", status: "withdrawn", was: "2,530 records", answer: null, moved: ["material_master:MARA.MTART"], why: ["The new extract changed the facts this answer rested on."] },
      { query: "Which plant holds most material_master records?", said_at: "2026-08-18T08:00:00Z", status: "revised", was: "Plant 1000 (61%)", answer: "Plant 1000 (64%)", moved: ["material_master:MARC.WERKS"], why: [] },
      { query: "How many business_partner records lack a tax number?", said_at: "2026-08-18T08:00:00Z", status: "stands", was: "412", answer: "412", moved: [], why: [] },
    ],
  }),
  "/aletheia/fact-graph/foresight": factGraph({
    days: 7,
    at_risk: [{ query: "Which plant holds most material_master records?", answer: "Plant 1000 (64%)", risk: 0.42 }],
    unrated: [{ query: "How many business_partner records lack a tax number?", watched_days: 2.5 }],
  }),
  "/aletheia/fact-graph/record": factGraph({
    answers: [{ query: "Which plant holds most material_master records?", answer: "Plant 1000 (64%)", status: "revised", since: 1787040000, revisions: 1 }],
    retractions: [{ query: "Which plant holds most material_master records?", status: "revised", at: 1787040000, was: "Plant 1000 (61%)", answer: "Plant 1000 (64%)", moved: ["material_master:MARC.WERKS"], seq: 41 }],
    looks: { count: 6, first: 1786435200, last: 1787040000 },
    ledger: { entries: 128, head: "9f2c4a1be07d3c55", verified: null },
  }),
  "/aletheia/fact-graph/learn": factGraph({ learn: [{ term: "plant", questions: 4, unlocks: 3, example: "Which plant holds most material_master records?" }, { term: "tax number", questions: 2, unlocks: 1, example: "How many business_partner records lack a tax number?" }] }),
};
const factProof = {
  answer: "2,904 material_master records have no material type (MARA.MTART), up from 2,530 in Run 11.",
  withheld: false, confidence: 0.91, basis: ["f-1", "f-2"], shelf_life: { expected_days: 7.4 },
  epistemic_coverage: { ratio: 0.86, matched: 6, required: 7, gaps: [], state: "partial" },
  calibration: { class: "count", accuracy: 0.9, error_rate: 0.1, calibrated_confidence: 0.88, refused: false, track_record: { confirmed: 18, falsified: 2 } },
  facts_retrieved: [
    { fact_id: "f-1", entity: "material_master:run v-12", attribute: "MARA.MTART blank", value: 2904, source: "extract", version: 12, verified_at: "2026-08-25T06:42:00Z" },
    { fact_id: "f-2", entity: "material_master:run v-11", attribute: "MARA.MTART blank", value: 2530, source: "extract", version: 11, verified_at: "2026-08-18T06:40:00Z" },
  ],
};

export function insightsRead(path: string, params: Record<string, unknown> = {}): unknown {
  if (path in factRead) return structuredClone(factRead[path]);
  if (path === "/aletheia/fact-graph/chat") return factGraph(structuredClone(factProof));
  if (path === "/aletheia/fact-graph/search") return factGraph({ results: [{ id: "n-1", label: `material_master ${String(params.q ?? "")}`, kind: "entity" }] });
  if (path === "/aletheia/cleaning-plan") return structuredClone(cleaningPlan);
  if (path === "/insights/findings") {
    const m = params.module;
    // A fresh array each read: acting unshifts into `acted`, and a reused reference would hide the new row from the cache.
    const mine = <T extends { module: string }>(rows: T[]) => rows.filter((r) => !m || r.module === m);
    return { currency: "ZAR", findings: mine([across, ...found]), changes: mine(changes), acted: mine(acted as { module: string }[]) };
  }
  if (path === "/insights/rules") {
    const rows = [across, ...found].filter((f) => f.module === "material_master").slice(0, Number(params.limit ?? 12)).map((f) => ({
      check_id: f.check_id, name: f.name, module: f.module, severity: f.severity, dimension: f.dimension, field: f.field,
      affected: f.affected, total: f.total, pass_rate: f.total ? Math.round((10_000 * (f.total - f.affected)) / f.total) / 10_000 : null,
      impact: f.impact, auto_fix_pct: f.auto_fix_pct, delta_affected: f.delta_affected,
    }));
    return { version_id: "v-12", rows };
  }
  if (path === "/insights/impact") return { version_id: null, scope: "current", version_ids: ["v-12"], rows: impact };
  if (path === "/insights/proven-cost") return {
    version_id: null, scope: "current", version_ids: ["v-12"], currency: "ZAR", rows: proven,
    cost_by_l1: sums("amount", proven.filter((r) => r.currency)), value_at_risk_by_l1: sums("value_at_risk", impact),
  };
  if (path === "/insights/root-causes") return { version_id: "v-12", clusters };
  if (path === "/insights/trends") return { lineage: [], runs, annotations: [] };
  if (path === "/insights/overview") return {
    version_id: "v-12", run_label: "Run 12", run_at: "2026-08-25T06:00:00Z",
    dqs: { composite: 82.4, previous: 81.9, delta: 0.5, tier: "fair", capped: true, cap_reason: "One critical rule fails" },
    blockers: { count: 3, previous: 4 }, auto_fixable: { records: 1_840, failing_records: 4_350, pct: 42.3, high_confidence: 1_120 },
    value_at_risk: { worst_l1: "Procure to pay", worst_l1_amount: 1_850_000, currency: "ZAR", features_blocked: 2 },
    narrative: "Purchasing master data holds most of the loss.",
  };
  if (path === "/insights/exec") return {
    version_id: "v-12", composite: 82.4, cap: 85, cap_reason: "One critical rule fails", narrative: "Purchasing master data holds most of the loss.",
    waterfall: [{ x: "Procure to pay", y: 9.1, l1: "Procure to pay" }, { x: "Order to cash", y: 5.2, l1: "Order to cash" }, { x: "Record to report", y: 3.3, l1: "Record to report" }],
  };
  if (path === "/insights/cleansing") return {
    version_id: "v-12", currency: "ZAR",
    steps: [{ key: "failing", label: "Failing records", records: 4_350 }, { key: "proposed", label: "Fix proposed", records: 2_900 }, { key: "high", label: "High confidence", records: 1_120 }, { key: "applied", label: "Applied", records: 410 }],
    by_module: [{ module: "material_master", failing: 3_100, proposed: 2_200, high: 900 }, { module: "business_partner", failing: 1_250, proposed: 700, high: 220 }],
    by_rule: [{ check_id: "MM035", proposed: 1_400, high: 600, auto: 300 }, { check_id: "MM003", proposed: 800, high: 320, auto: 110 }],
  };
  if (path === "/insights/owners") return {
    owners: [{ owner: "Purchasing", score: 79.5, delta: 1.2, open_by_severity: { critical: 1, high: 4 }, fixed_since_baseline: 212, oldest_item_age_days: 34, digest: "weekly", user_id: null, schedule: "Mon 07:00", last_sent: null }],
  };
  if (path.startsWith("/insights/duplicates/")) return {
    nodes: [{ id: "100234", size: 1, label: "100234" }, { id: "100871", size: 1, label: "100871" }],
    edges: [{ source: "100234", target: "100871", label: "0.93" }], thresholds: { auto_merge: 0.95, review_floor: 0.8 },
  };
  if (path === "/insights/engine-drivers") return structuredClone(engineDrivers);
  if (path === "/aletheia/engine") return structuredClone(engineStatus);
  if (path === "/aletheia/foresight") return structuredClone(foresight);
  if (path === "/aletheia/reason") return structuredClone(reason);
  if (path === "/aletheia/sentinel") return sentinel(String(params.module ?? "material_master"));
  return NONE_INSIGHTS;
}
