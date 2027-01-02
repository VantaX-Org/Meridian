/**
 * Verified fixes fixture, shaped like api/routes/aletheia_fix_drafts.py: per-object coverage and two pending drafts.
 * Approve and reject flip the status. Masks are shapes (A upper, a lower, 9 digit), never values; no record names a person.
 */
import type { FixBulkRun, FixDraft, FixCoverage, FixQuality } from "../fix-drafts";

export const NONE_FIX_DRAFTS = Symbol("not a fix drafts path");

const refuse = (status: number, detail: unknown): never => {
  throw Object.assign(new Error(String(detail)), { status, response: { status, data: { detail } } });
};

const LEGEND = { A: "upper-case letter", a: "lower-case letter", "9": "digit", "~": "space", "?": "other character" };

const seed = (): FixDraft[] => [
  {
    rule_id: "MM_FIX_DEMO_1", module: "material_master", field: "MARA.MATNR", rule_text: "Material number must be upper case", field_text: "Material number",
    status: "pending", source: "deterministic", steps: [{ op: "upper" }], confidence: "low", errors: [], llm_tried: false, drafted_at: "2026-08-19T08:10:00+00:00",
    shape: { total_failing: 412, blank: 0, masks: [{ mask: "aaa999", count: 301 }, { mask: "Aaa999", count: 111 }], other_masks: 0, lengths: [{ length: 6, count: 412 }], case: { upper: 0, lower: 301, mixed: 111 }, leading_ws: 0, trailing_ws: 0, inner_ws: 0, legend: LEGEND },
    verification: { failing: 412, fixed: 412, rejected: 0, still_failing: 0, touched_passing: 0, broken: 0 },
  },
  {
    rule_id: "SD_FIX_DEMO_2", module: "sd_customer_master", field: "KNA1.SORTL", rule_text: "Search term must be upper case without spaces", field_text: "Sort field",
    status: "pending", source: "llm", steps: [{ op: "strip" }, { op: "upper" }], confidence: "low", errors: [], llm_tried: true, drafted_at: "2026-08-19T08:12:00+00:00",
    shape: { total_failing: 96, blank: 0, masks: [{ mask: "~AAAA", count: 40 }, { mask: "aaaa", count: 56 }], other_masks: 0, lengths: [{ length: 4, count: 56 }, { length: 5, count: 40 }], case: { upper: 40, lower: 56, mixed: 0 }, leading_ws: 40, trailing_ws: 0, inner_ws: 0, legend: LEGEND },
    verification: { failing: 96, fixed: 90, rejected: 0, still_failing: 6, touched_passing: 0, broken: 0 },
  },
  {
    rule_id: "AP084", module: "accounts_payable", field: "LFB1.LNRZE", rule_text: "Head office account does not exist or is flagged for deletion", field_text: "Head office",
    status: "pending", source: "derived", kind: "snap_target_keys", basis: { kind: "snap_target_keys", object: "LFB1.LNRZE", target: "LFA1.LIFNR" },
    steps: [{ op: "snap_source" }], confidence: "high", errors: [], llm_tried: false, drafted_at: "2026-08-19T08:14:00+00:00", drafted_by: "00000000-0000-0000-0000-0000000000a1",
    shape: { total_failing: 38, blank: 0, masks: [{ mask: "999999", count: 38 }], other_masks: 0, lengths: [{ length: 6, count: 38 }], case: { upper: 0, lower: 0, mixed: 0 }, leading_ws: 0, trailing_ws: 0, inner_ws: 0, legend: LEGEND },
    verification: { failing: 38, fixed: 37, rejected: 0, still_failing: 1, touched_passing: 0, broken: 0 },
  },
  {
    rule_id: "move:material:view_without_material:material_plant", module: "material_master", field: null, status: "pending", source: "registry", kind: "instruction",
    basis: { kind: "registry", object: "material.material_plant", target: null }, message_id: "check.material.view_without_material",
    instruction: "Load the material's basic data first, or drop the plant view.", steps: [], confidence: null, errors: [], llm_tried: false, drafted_at: "2026-08-19T08:15:00+00:00",
  },
];

const BULK: FixBulkRun = {
  status: "done", started_at: "2026-08-19T08:00:00+00:00", finished_at: "2026-08-19T08:16:00+00:00", use_llm: false,
  modules: [
    { module: "material_master", version_id: "v-demo-1", failing: 41, drafted: 17, instructions: 1, decided: 2, none: { blank_needs_person: 14, relation_needs_person: 7 } },
    { module: "accounts_payable", version_id: "v-demo-1", failing: 12, drafted: 5, instructions: 0, decided: 0, none: { relation_needs_person: 6, nothing_verified: 1 } },
  ],
};

/** Measured from the shipped rule packs by fix_drafter.coverage (five objects). */
const COVERAGE: FixCoverage[] = [
  {"module": "business_partner", "with_fix": 44, "rules": 384, "explicit": 10, "implicit": 74, "derived": 26, "executable": 110, "by_kind": {"explicit": 10, "snap_check_table": 40, "snap_target_keys": 26, "conform_pattern": 8, "snap_value_list": 26}, "no_fix": {"blank_needs_person": 33, "relation_needs_person": 204, "duplicate_needs_merge": 23, "judgement_needed": 10, "reference_needs_person": 4}},
  {"module": "employee_central", "with_fix": 463, "rules": 1531, "explicit": 110, "implicit": 517, "derived": 116, "executable": 743, "by_kind": {"conform_pattern": 331, "snap_check_table": 164, "explicit": 110, "snap_target_keys": 116, "copy_equal": 5, "snap_value_list": 17}, "no_fix": {"blank_needs_person": 269, "relation_needs_person": 403, "duplicate_needs_merge": 57, "judgement_needed": 46, "reference_needs_person": 13}},
  {"module": "hcm", "with_fix": 510, "rules": 967, "explicit": 4, "implicit": 651, "derived": 120, "executable": 775, "by_kind": {"snap_target_keys": 71, "conform_pattern": 387, "snap_check_table": 145, "explicit": 4, "copy_equal": 3, "date_dats": 49, "snap_value_list": 116}, "no_fix": {"blank_needs_person": 25, "relation_needs_person": 136, "reference_needs_person": 8, "duplicate_needs_merge": 6, "judgement_needed": 16, "stale_needs_owner": 1}},
  {"module": "material_master", "with_fix": 471, "rules": 1455, "explicit": 244, "implicit": 431, "derived": 53, "executable": 728, "by_kind": {"explicit": 244, "snap_domain": 24, "snap_check_table": 180, "snap_target_keys": 52, "conform_pattern": 127, "snap_value_list": 100, "date_dats": 1}, "no_fix": {"blank_needs_person": 96, "relation_needs_person": 447, "duplicate_needs_merge": 45, "stale_needs_owner": 2, "reference_needs_person": 117, "judgement_needed": 20}},
  {"module": "sd_customer_master", "with_fix": 452, "rules": 1162, "explicit": 117, "implicit": 525, "derived": 49, "executable": 691, "by_kind": {"conform_pattern": 193, "explicit": 117, "snap_check_table": 190, "snap_target_keys": 49, "snap_value_list": 137, "copy_equal": 5}, "no_fix": {"blank_needs_person": 38, "relation_needs_person": 281, "duplicate_needs_merge": 25, "reference_needs_person": 61, "stale_needs_owner": 7, "multi_value": 1, "judgement_needed": 58}},
];

let state = seed();
export const resetFixDrafts = () => { state = seed(); };

const band = (b: string, promised: number, decided = 0, kept = 0, low: number | null = null, high: number | null = null) =>
  ({ band: b, promised, decided, kept, share: decided ? kept / decided : null, low, high });
const QUALITY: FixQuality = {
  min_n: 20,
  modules: [
    {
      module: "material_master", check_id: "", open: 1840, with_fix: 612, coverage: 0.3326, decided: 410, kept: 299, acceptance: 0.7293,
      bands: [band("high", 0.9, 250, 228, 0.8704, 0.9412), band("medium", 0.6, 120, 50, 0.3324, 0.5061), band("low", 0.3, 40, 21, 0.375, 0.6706)],
      rules: [
        { check_id: "MM-001", open: 900, with_fix: 540, coverage: 0.6, decided: 300, kept: 262, acceptance: 0.8733 },
        { check_id: "MM-014", open: 640, with_fix: 72, coverage: 0.1125, decided: 110, kept: 37, acceptance: 0.3364 },
        { check_id: "MM-142", open: 300, with_fix: 0, coverage: 0, decided: 0, kept: 0, acceptance: null },
      ],
    },
    {
      module: "sd_customer_master", check_id: "", open: 420, with_fix: 96, coverage: 0.2286, decided: 12, kept: 9, acceptance: 0.75,
      bands: [band("high", 0.9), band("medium", 0.6, 12, 9, 0.4677, 0.9111), band("low", 0.3)],
      rules: [{ check_id: "SD-007", open: 420, with_fix: 96, coverage: 0.2286, decided: 12, kept: 9, acceptance: 0.75 }],
    },
  ],
};

export function fixDraftsRead(path: string): unknown {
  if (path === "/fix-quality") return QUALITY;
  if (path === "/aletheia/fix-drafts/coverage") return { modules: COVERAGE };
  if (path === "/aletheia/fix-drafts/bulk") return BULK;
  return path === "/aletheia/fix-drafts" ? { drafts: state } : NONE_FIX_DRAFTS;
}

export function fixDraftsWrite(method: string, path: string, body: unknown): unknown {
  if (method !== "POST" || !path.startsWith("/aletheia/fix-drafts")) return NONE_FIX_DRAFTS;
  if (path === "/aletheia/fix-drafts/bulk") return { status: "queued", task_id: "task-demo" };
  if (path === "/aletheia/fix-drafts/approve-many") {
    const ids = (body as { rule_ids?: string[] } | undefined)?.rule_ids ?? [];
    return { results: ids.map((id) => {
      const d = state.find((x) => x.rule_id === id);
      if (!d) return { rule_id: id, error: "No draft for this rule." };
      if (d.status !== "pending") return { rule_id: id, error: "The draft is already decided." };
      d.status = "approved";
      return { rule_id: id, status: "approved" };
    }) };
  }
  const m = path.match(/^\/aletheia\/fix-drafts\/([^/]+)\/(approve|reject)$/);
  if (m) {
    const d = state.find((x) => x.rule_id === decodeURIComponent(m[1]));
    if (!d) return refuse(404, "No draft for this rule.");
    if (d.status !== "pending") return refuse(409, "The draft is already decided.");
    d.status = m[2] === "approve" ? "approved" : "rejected";
    d.note = (body as { note?: string } | undefined)?.note ?? null;
    return d;
  }
  const b = body as { module?: string; rule_id?: string } | undefined;
  if (!b?.rule_id || !b.module) return refuse(409, "No extraction to draft against.");
  if (state.some((x) => x.rule_id === b.rule_id && x.status !== "none")) return refuse(409, "This rule already has a fix.");
  const d: FixDraft = {
    rule_id: b.rule_id, module: b.module, field: "MARA.MTART", rule_text: "Material type is mandatory", field_text: "Material type",
    status: "pending", source: "deterministic", steps: [{ op: "strip" }, { op: "upper" }], confidence: "low", errors: [], llm_tried: false, drafted_at: "2026-09-07T08:00:00+00:00",
    shape: { total_failing: 44, blank: 0, masks: [{ mask: "aa", count: 44 }], other_masks: 0, lengths: [{ length: 2, count: 44 }], case: { upper: 0, lower: 44, mixed: 0 }, leading_ws: 0, trailing_ws: 0, inner_ws: 0, legend: LEGEND },
    verification: { failing: 44, fixed: 44, rejected: 0, still_failing: 0, touched_passing: 0, broken: 0 },
  };
  state.unshift(d);
  return d;
}
