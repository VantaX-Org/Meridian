/** Findings fixture, shaped like api/routes/findings.py, work.py (search) and runs.py (cause clusters). Built from the work groups so both screens agree. */
import type { FindingIntel, FindingRow, FindingsAggregate, FindingsView } from "../findings";
import { workGroups, workRecords } from "./work-fixture";

export const NONE_FINDINGS = Symbol("not a findings path");

type Params = Record<string, string | number | boolean | undefined>;
let views: FindingsView[] = [];
export const resetFindingsFixture = () => { views = []; };

function rows(p: Params): FindingRow[] {
  const g = workGroups({ module: p.module as string | undefined });
  return g.groups
    .filter((x) => x.records > 0 && (!p.severity || x.severity === p.severity))
    .map((x) => ({
      id: `fd-${x.check_id}`,
      version_id: x.version_id ?? "",
      module: x.module,
      check_id: x.check_id,
      severity: x.severity as FindingRow["severity"],
      dimension: x.dimension,
      affected_count: x.records,
      total_count: x.population,
      pass_rate: x.population ? 1 - x.records / x.population : null,
      remediation_text: x.message,
      business_name: x.message,
    }));
}

export function findingsRead(path: string, params: Params = {}): unknown {
  if (path === "/findings" && params.failing) {
    const f = rows(params);
    return { findings: f, total: f.length };
  }
  if (path === "/findings/aggregate") {
    const f = rows(params);
    const severity = { critical: 0, high: 0, medium: 0, low: 0 };
    for (const r of f) severity[r.severity] += 1;
    const out: FindingsAggregate = { total: f.length, affected_records: f.reduce((n, r) => n + r.affected_count, 0), severity };
    return out;
  }
  if (path === "/findings/intel") return intel(String(params.version_id ?? ""), String(params.check_id ?? ""));
  if (path === "/saved-views") return { views };
  if (path === "/work/search") {
    const q = String(params.q ?? "").toLowerCase();
    const items = workRecords({ q, limit: 20, status: "to_fix" }).items.map((r) => ({ module: r.module, version_id: r.version_id ?? "", record_key: r.record_key, name: r.name, issues: r.checks.length, status: r.status, severity: r.severity }));
    return { items };
  }
  if (path === "/config-pairing/finding-context") {
    return {
      object: "T134", system_id: "sys-ecc-demo", target_label: "S/4HANA baseline", baseline: true,
      source: ["ROH", "HALB", "FERT", "ZSPR", "ZSRV"], target: ["ROH", "HALB", "FERT", "DIEN"],
      missing: ["ZSPR", "ZSRV"], missing_total: 2,
    };
  }
  const ap = /^\/findings\/rules\/([^/]+)\/applicability$/.exec(path);
  if (ap) {
    return {
      check_id: decodeURIComponent(ap[1]), module: String(params.module ?? "material_master"), object: "T134",
      systems: [
        { system_id: "sys-ecc-demo", name: "Demo ECC source", system_type: "ecc", applicability: "applies", reason: "Material types are configured in T134 on this system.", object: "T134",
          configured_in: [{ object: "T134", kind: "img", path: "Logistics - General > Material Master > Basic Settings > Material Types", tcode: "OMS2" }] },
        { system_id: "sys-s4-demo", name: "Demo S/4HANA target", system_type: "s4hana", applicability: "applies_by_default", reason: "No configuration loaded yet; the rule applies by default.", object: "T134", configured_in: [] },
      ],
    };
  }
  const rc = /^\/findings\/([^/]+)\/report-context$/.exec(path);
  if (rc) {
    const id = decodeURIComponent(rc[1]);
    const check = id.replace(/^fd-/, "");
    return {
      finding_id: id, check_id: check, module: "material_master",
      report_context: {
        cross_finding_patterns: [{ pattern_description: "Records missing a base unit also miss a material group.", affected_check_ids: [check, "MAT-MATKL-001"], shared_record_count: 412, recommended_approach: "Fix both fields in one upload." }],
        effort_estimate: { check_id: check, affected_count: 137, fix_complexity: "low", estimated_person_hours: 6, estimation_basis: "Single-field value fix, bulk upload" },
        fix_sequence: { sequence: 2, check_id: check, reason: "Fix after material type so the defaults derive correctly." },
        flags: [{ check_id: check, flag: "Blocks migration load" }],
        executive_summary: "137 materials fail this rule; most come from one plant roll-out.",
      },
    };
  }
  const m = /^\/runs\/([^/]+)\/cause-clusters$/.exec(path);
  if (m) {
    const ids = rows({}).map((r) => r.check_id);
    return {
      version_id: decodeURIComponent(m[1]),
      records_read: 61816,
      truncated: false,
      clusters: ids.length < 2 ? [] : [{
        size: 2,
        rule_ids: ids.slice(0, 2),
        shared_records: 412,
        jaccard: 0.91,
        shared_cause: { text: "Most of these records come from the 2019 plant roll-out.", basis: "Seen on 372 of 412 shared records" },
        suggested_fix: { text: "Fix the plant template once; both rules clear.", basis: "Largest rule's remediation text" },
        sample_record_keys: ["100200", "100207", "100214"],
      }],
    };
  }
  return NONE_FINDINGS;
}

export function findingsWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  if (method === "POST" && path === "/saved-views") {
    const name = String(body.name ?? "").trim();
    const v: FindingsView = { id: `sv-${views.length + 1}`, name, filters: (body.filters ?? {}) as Record<string, string>, created_at: new Date().toISOString() };
    views = [...views.filter((x) => x.name !== name), v];
    return v;
  }
  const m = /^\/saved-views\/([^/]+)$/.exec(path);
  if (method === "DELETE" && m) {
    views = views.filter((x) => x.id !== decodeURIComponent(m[1]));
    return undefined;
  }
  return NONE_FINDINGS;
}

/** The card's intelligence: a move check reads its structural cause and the registry's fix, no shadow load yet; a rule
 * reads the change-document origin, the impact model, a predicted load failure learned from past logs and a verified
 * derived draft. No record names a person. */
export function intel(versionId: string, checkId: string): FindingIntel {
  if (checkId.startsWith("move:")) {
    const [, model, check, table] = checkId.split(":");
    return {
      version_id: versionId, check_id: checkId, module: "material_master", finding_type: "move",
      root_cause: { kind: "structural", confidence: "high", basis: "move_registry", detail: { message_id: `check.${model}.${check}`, message: "a plant view of a material with no basic data", table }, origin: null, source_edits: 0, unknown_reason: null },
      impact: { features: [], score: { before: 71.4, after: 74.9, delta: 3.5, breaches_cleared: [], verdict_before: "at-risk", verdict_after: "at-risk", gates_opened: 0 }, downstream: ["mm_purchasing", "sd_sales_orders"], blocks_load: true, unknown_reason: null },
      prediction: { state: "no_shadow_load", run_id: null, records: null, of: null, groups: [] },
      fix: { status: "pending", source: "registry", kind: "instruction", basis: { kind: "registry", object: `${model}.${table}`, target: "[MO] p.95" }, steps: [], verification: null, confidence: null, instruction: "Load the material's basic data first, or drop the plant view.", workflow_status: null, reason: null },
    };
  }
  return {
    version_id: versionId, check_id: checkId, module: "material_master", finding_type: "rule",
    root_cause: { kind: "origin", confidence: "medium", basis: "change_documents", detail: {}, origin: { origin: "interface", tcode: "BAPI_MATERIAL_SAVEDATA", share: 82.5, share_low: 79.1, share_high: 85.4, analysed: 500, total: 1840 }, source_edits: 3, unknown_reason: null },
    impact: {
      features: [{ feature: "Procurement", system: "SAP ECC", impact: "full_block", l1: "procure_to_pay", transactions: ["ME21N", "ME51N"] }, { feature: "Inventory valuation", system: "SAP ECC", impact: "degraded", l1: "record_to_report", transactions: [] }],
      score: { before: 71.4, after: 78.2, delta: 6.8, breaches_cleared: [checkId], verdict_before: "at-risk", verdict_after: "at-risk", gates_opened: 1 }, downstream: ["mm_purchasing"], blocks_load: true, unknown_reason: null,
    },
    prediction: { state: "will_fail", run_id: "mr-demo-1", records: 412, of: 1840, groups: [{ predictor: "SL-CT", words: "Value not in the target's check table", target_table: "MARA", target_field: "MTART", records: 412, severity: "high", message: { class: "M3", number: "305", text: null, support: 0.93 }, learned_from_log: true, precision: 0.91 }] },
    fix: { status: "pending", source: "derived", kind: "snap_check_table", basis: { kind: "snap_check_table", object: "MARA.MTART", target: "T134.MTART" }, steps: [{ op: "snap_source" }], verification: { failing: 1840, fixed: 1790, broken: 0 }, confidence: "high", instruction: null, workflow_status: null, reason: null },
  };
}
