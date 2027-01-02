/**
 * Migration analysis fixture, shaped like api/routes/migration.py: two analyses of the ECC production material and
 * business partner data against S/4HANA, their gaps, the records that will not load, and an editable field map and
 * value map. Writes change the in-memory map until the page reloads.
 */
import type { FieldMapping, LoadEvent, MoveFinding, MovePrerequisite, TargetTemplate, ValueEntry, WorkbookReport } from "../migration";
import moveEn from "@/lib/v2/i18n/move/en.json";

const refuse = (detail: string, code = 409): never => {
  throw Object.assign(new Error(detail), { status: code, response: { status: code, data: { detail } } });
};

export const NONE_MIGRATION = Symbol("not a migration path");

const ECC = "a1b2c3d4-0001-4000-8000-000000000001";
const S4 = "a1b2c3d4-0002-4000-8000-000000000002";
const S4C = "a1b2c3d4-0004-4000-8000-000000000004"; // fixtures/runs.ts S4C_ID: an S/4HANA Cloud target
const CNQ = "a1b2c3d4-0005-4000-8000-000000000005"; // fixtures/runs.ts CNQ_ID: a SAP Concur target

let runs = [
  {
    id: "mig-0002", mode: "source_to_destination", source_system_id: ECC, dest_system_id: S4, source_version_id: "v-mm",
    target_release: "s4hana", target_connected: true, modules: ["material_master", "business_partner"], status: "analysed",
    readiness_verdict: "no-go", readiness_score: 87.4, critical_count: 3, records_total: 48_210, records_blocked: 6_071,
    error_detail: null, created_at: "2026-07-31T06:12:00Z", completed_at: "2026-07-31T06:41:00Z",
    key_mapping: { material_master: { scenario_id: "ks-0001", agreed_at: "2026-07-30T09:00:00Z", objects: { MATNR: { mapped: 1_240, applied: true, reason: null, awaiting_numbers: 340 }, KUNNR: { mapped: 0, applied: false, reason: "too_large", awaiting_numbers: 0 } }, not_in_mapping: 12 } },
  },
  {
    id: "mig-0001", mode: "s4_dry_run", source_system_id: ECC, dest_system_id: null, source_version_id: "v-mm",
    target_release: "s4hana", target_connected: false, modules: ["material_master"], status: "analysed",
    readiness_verdict: "conditional", readiness_score: 92.1, critical_count: 0, records_total: 31_500, records_blocked: 2_488,
    error_detail: null, created_at: "2026-07-23T09:03:00Z", completed_at: "2026-07-23T09:20:00Z",
  },
  {
    id: "mig-0003", mode: "source_to_destination", source_system_id: ECC, dest_system_id: S4, source_version_id: "v-mm",
    target_release: "s4hana", target_connected: true, modules: ["material_master"], status: "analysed",
    readiness_verdict: "conditional", readiness_score: 90.3, critical_count: 0, records_total: 12_000, records_blocked: 410,
    error_detail: null, created_at: "2026-07-21T07:00:00Z", completed_at: "2026-07-21T07:12:00Z",
  },
  {
    id: "mig-0004", mode: "source_to_destination", source_system_id: ECC, dest_system_id: S4C, source_version_id: "v-mm",
    target_release: "s4hana", target_connected: true, modules: ["business_partner"], status: "analysed",
    readiness_verdict: "conditional", readiness_score: 88.0, critical_count: 0, records_total: 3, records_blocked: 0,
    error_detail: null, created_at: "2026-08-03T07:00:00Z", completed_at: "2026-08-03T07:05:00Z",
  },
  {
    id: "mig-0005", mode: "source_to_destination", source_system_id: ECC, dest_system_id: CNQ, source_version_id: "v-mm",
    target_release: "concur", target_connected: true, modules: ["hcm"], status: "analysed",
    readiness_verdict: "conditional", readiness_score: 89.0, critical_count: 0, records_total: 3, records_blocked: 0,
    error_detail: null, created_at: "2026-08-04T07:00:00Z", completed_at: "2026-08-04T07:05:00Z",
  },
];

const gaps = [
  { module: "material_master", gap_type: "value_unmapped", severity: "critical", grounded: true, n: 3_120, records: 2_904, fields: 2 },
  { module: "material_master", gap_type: "length_truncation", severity: "high", grounded: true, n: 1_412, records: 1_412, fields: 1 },
  { module: "material_master", gap_type: "obsolete_target", severity: "critical", grounded: true, n: 2, records: 0, fields: 2 },
  { module: "business_partner", gap_type: "key_collision", severity: "critical", grounded: true, n: 214, records: 428, fields: 1 },
  { module: "business_partner", gap_type: "check_table_value", severity: "medium", grounded: true, n: 1_327, records: 1_327, fields: 1 },
  { module: "material_master", gap_type: "unmapped_field", severity: "low", grounded: false, n: 18, records: 0, fields: 18 },
];

const findings = [
  { module: "material_master", source_table: "MARA", record_key: "000000000010004711", source_field: "MARA.MTART", source_value: "ZROH", dest_table: "MARA", target_field: "MARA.MTART", target_value: null, gap_type: "value_unmapped", severity: "critical", detail: "ZROH is not a material type in the target and has no value map entry.", provenance: "target_dictionary", grounded: true },
  { module: "material_master", source_table: "MARA", record_key: "000000000010004712", source_field: "MARA.MTART", source_value: "ZROH", dest_table: "MARA", target_field: "MARA.MTART", target_value: null, gap_type: "value_unmapped", severity: "critical", detail: "ZROH is not a material type in the target and has no value map entry.", provenance: "target_dictionary", grounded: true },
  { module: "material_master", source_table: "MAKT", record_key: "000000000010009001", source_field: "MAKT.MAKTX", source_value: "Hydraulic hose assembly 3/4in 2-wire braid 1.2m with crimped fittings", dest_table: "MAKT", target_field: "MAKT.MAKTX", target_value: "Hydraulic hose assembly 3/4in 2-wire", gap_type: "length_truncation", severity: "high", detail: "The value is 70 characters; the target field holds 40.", provenance: "target_dictionary", grounded: true },
  { module: "material_master", source_table: "MARA", record_key: null, source_field: "MARA.ZZOLD", source_value: null, dest_table: "MARA", target_field: "MARA.ZZOLD", target_value: null, gap_type: "obsolete_target", severity: "critical", detail: "The field does not exist in the target release.", provenance: "target_dictionary", grounded: true },
  { module: "business_partner", source_table: "KNA1", record_key: "0000100234", source_field: "KNA1.KUNNR", source_value: "0000100234", dest_table: "BUT000", target_field: "BUT000.PARTNER", target_value: "0000100234", gap_type: "key_collision", severity: "critical", detail: "A supplier with the same number becomes the same business partner.", provenance: "target_dictionary", grounded: true },
  { module: "business_partner", source_table: "KNA1", record_key: "0000100871", source_field: "KNA1.LAND1", source_value: "UK", dest_table: "BUT020", target_field: "ADRC.COUNTRY", target_value: null, gap_type: "check_table_value", severity: "medium", detail: "UK is not in check table T005; the target expects GB.", provenance: "target_config", grounded: true },
];

const records = [
  { module: "material_master", source_table: "MARA", record_key: "000000000010004711", status: "load_fail", reasons: ["MARA.MTART: ZROH has no target value"] },
  { module: "material_master", source_table: "MARA", record_key: "000000000010004712", status: "load_fail", reasons: ["MARA.MTART: ZROH has no target value"] },
  { module: "business_partner", source_table: "KNA1", record_key: "0000100234", status: "load_fail", reasons: ["Business partner number collides with supplier 0000100234"] },
  { module: "material_master", source_table: "MARA", record_key: "000000000010000001", status: "load_ready", reasons: [] },
  { module: "material_master", source_table: "MARA", record_key: "000000000010000002", status: "load_ready", reasons: [] },
];

const def = (type: string, length: number, description: string, check_table: string | null = null) => ({ type, length, decimals: 0, check_table, description });
let fieldMap: FieldMapping[] = [
  { id: "fm-1", module: "material_master", source_field: "MARA.MTART", dest_system_type: "s4hana", dest_table: "MARA", dest_field: "MTART", value_map: true, origin: "identity", transform_note: null, is_confirmed: true, source_def: def("CHAR", 4, "Material type", "T134"), target_def: def("CHAR", 4, "Material type", "T134") },
  { id: "fm-2", module: "material_master", source_field: "MAKT.MAKTX", dest_system_type: "s4hana", dest_table: "MAKT", dest_field: "MAKTX", value_map: false, origin: "sap_standard", transform_note: "Shorten to 40 characters", is_confirmed: false, source_def: def("CHAR", 70, "Material description (legacy Z length)"), target_def: def("CHAR", 40, "Material description") },
  { id: "fm-3", module: "material_master", source_field: "MARA.ZZOLD", dest_system_type: "s4hana", dest_table: null, dest_field: null, value_map: false, origin: "steward", transform_note: "Not migrated", is_confirmed: true, source_def: def("CHAR", 10, "Old material reference"), target_def: null },
  { id: "fm-4", module: "material_master", source_field: "MARC.PLIFZ", dest_system_type: "s4hana", dest_table: "MARC", dest_field: "PLIFZ", value_map: false, origin: "identity", transform_note: null, is_confirmed: false, source_def: def("NUMC", 3, "Planned delivery time in days"), target_def: def("DEC", 3, "Planned delivery time in days") },
];
let valueMap: ValueEntry[] = [
  { id: "vm-1", target_field: "MARA.MTART", source_value: "ZFRT", target_value: "FERT", note: "Finished goods", updated_at: "2026-07-29T10:00:00Z", status: "confirmed", proposed_by: "u-steward", decided_by: "u-owner" },
  { id: "vm-2", target_field: "MARA.MTART", source_value: "ZROH", target_value: "ROH", note: "Raw materials", updated_at: "2026-08-03T09:00:00Z", status: "proposed", proposed_by: "u-steward", decided_by: null },
];

const field = (f: string, description: string, compared: number, differing: number, real = differing) => ({ field: f, description, in_target_extract: true, compared, matched: compared - differing, differing, expected_differences: differing - real, real_differences: real });
const reconTables = [
  { table: "MARA", description: "General material data", comparable: true, reason: null, key_fields: ["MATNR"], expected: 41_990, found: 41_902, missing: 88, unexpected: 3, duplicate_expected: 0, duplicate_found: 0, capped: true, records_total: { missing: 88, differing: 143, unexpected: 3 }, expected_differences: 52, real_differences: 21, causes: { value_mapping: 52, real: 21 },
    fields: [field("MTART", "Material type", 41_990, 61, 9), field("MATKL", "Material group", 41_990, 12, 12), field("MEINS", "Base unit of measure", 41_990, 0)] },
  { table: "MAKT", description: "Material descriptions", comparable: true, reason: null, key_fields: ["MATNR", "SPRAS"], expected: 41_990, found: 41_880, missing: 110, unexpected: 0, duplicate_expected: 0, duplicate_found: 0, capped: true, records_total: { missing: 110, differing: 70, unexpected: 0 }, expected_differences: 70, real_differences: 0, causes: { truncation: 70 },
    fields: [field("MAKTX", "Material description", 41_990, 70, 0)] },
  { table: "MARC", description: "Plant data for material", comparable: false, reason: "target_extract_partial", key_fields: ["MATNR", "WERKS"], expected: 0, found: 0, missing: 0, unexpected: 0, duplicate_expected: 0, duplicate_found: 0, capped: false, records_total: { missing: 0, differing: 0, unexpected: 0 }, fields: [] },
];
const reconRecords = [
  { kind: "missing", key: "MATNR=000000000010004801", source_record: "MARA:000000000010004801", field: null, expected: null, found: null },
  { kind: "missing", key: "MATNR=000000000010004802", source_record: "MARA:000000000010004802", field: null, expected: null, found: null },
  { kind: "differing", key: "MATNR=000000000010004711", source_record: "MARA:000000000010004711", field: "MTART", expected: "ROH", found: "HALB", cause: "real", ddic: { description: "Material type", type: "CHAR", length: 4, conversion_exit: null, lowercase: false } },
  { kind: "differing", key: "MATNR=000000000010009001|SPRAS=E", source_record: "MAKT:000000000010009001", field: "MAKTX", expected: "Hydraulic hose assembly 3/4in 2-wire braid, 1200 mm", found: "Hydraulic hose assembly 3/4in 2-wire bra", cause: "truncation", ddic: { description: "Material description", type: "CHAR", length: 40, conversion_exit: null, lowercase: true } },
  { kind: "differing", key: "MATNR=000000000010004712", source_record: "MARA:000000000010004712", field: "MTART", expected: "ZFRT", found: "FERT", cause: "value_mapping", ddic: { description: "Material type", type: "CHAR", length: 4, conversion_exit: null, lowercase: false } },
  { kind: "differing", key: "LIFNR=0000100234", source_record: "LFA1:0000100234", field: "NAME1", expected: null, found: null, withheld: true },
  { kind: "unexpected", key: "MATNR=000000000010004711", source_record: "MARA:000000000010004711", field: null, expected: null, found: null },
] as const;
const recon = {
  reconciliation_id: "rec-0001", run_id: "mig-0002", status: "done", error_detail: null, target_system_id: S4, target_version_id: "v-s4-3",
  target_synced_at: "2026-08-03T04:10:00Z", created_at: "2026-08-03T06:00:00Z", completed_at: "2026-08-03T06:04:00Z", stale: false,
  latest_target_synced_at: "2026-08-03T04:10:00Z", record_cap: 100,
  summary: { tables: 3, comparable: 2, expected: 83_980, found: 83_782, missing: 198, unexpected: 3, differing_fields: 143, expected_differences: 122, real_differences: 21, basis: "snapshot", snapshot_export_id: "exp-0001", snapshot_exported_at: "2026-08-02T09:30:00Z" },
  automatic: true,
  previous: { created_at: "2026-07-29T06:00:00Z", summary: { tables: 3, comparable: 2, expected: 83_980, found: 83_541, missing: 439, unexpected: 3, differing_fields: 201 } },
  tables: reconTables,
  scores: [
    { module: "material_master", source: 78.2, projected: 91.4, actual: 88.9, actual_reason: null, reasons: [
      { check_id: "MM-MTART-001", description: "Material type exists in the target", severity: "high", dimension: "validity", source_pass_rate: 93.1, target_pass_rate: 99.8, change: 6.7 },
      { check_id: "MM-MAKTX-004", description: "Description fits the target field length", severity: "medium", dimension: "completeness", source_pass_rate: 96.6, target_pass_rate: 99.7, change: 3.1 },
    ] },
    { module: "business_partner", source: 81.0, projected: 90.2, actual: null, actual_reason: "no_target_findings_for_module", reasons: [] },
  ],
};
/** A reconciliation that failed because the target system was never extracted. */
const reconNoTarget = {
  ...recon, reconciliation_id: "rec-0003", run_id: "mig-0003", status: "failed", error_detail: "The target system has no completed analysis. Extract the target first.",
  needs_target_extraction: true, target_system_id: null, target_version_id: null, target_synced_at: null, completed_at: null, automatic: false, previous: null, summary: {}, tables: [], scores: [],
};
/** A check of a target workbook: one sheet filled with a held row, one short of a required column, one not filled. */
export const fixtureWorkbookReport = (): WorkbookReport => ({
  summary: { sheets: 3, filled_sheets: 2, columns: 24, matched_columns: 11, mandatory_unmapped: 2, rows: 120, ready: 118, held: 2, mandatory_sheets_empty: 0, mapped_values: 14 },
  format: { id: "xlsx", same: true, written_as: "zip", skipped: [] },
  country_unchecked: [{ sheet: "Biographical Information", id: "national-id", label: "National ID" }],
  sheets: [
    { name: "Biographical Information", kind: "definition", table: "PERPERSON", columns: 8, added_keys: ["personIdExternal"], matched: 6, rows: 60, ready: 59, held: 1, known: true, unmapped: [{ id: "country-of-birth", label: "Country Of Birth", mandatory: false }] },
    { name: "Job Information", kind: "definition", table: "EMPJOB", columns: 12, added_keys: ["userId"], matched: 5, rows: 60, ready: 59, held: 1, known: true, unmapped: [{ id: "event-reason", label: "Event Reason", mandatory: true }, { id: "pay-grade", label: "Pay Grade", mandatory: true, learned: true }, { id: "seniority-band", label: "Seniority Band", mandatory: false, not_in_system: true }, { id: "ZZGRADE", label: "Grade code", mandatory: false, candidates: ["PA0001", "PA0008"] }] },
    { name: "Social Accounts", kind: "definition", table: null, columns: 4, added_keys: [], matched: 0, rows: 0, ready: 0, held: 0, known: false, unmapped: [] },
  ],
  reasons: { too_long: 1, bad_date: 1 },
  held: [
    { sheet: "Biographical Information", record: "EMP-0001", field: "Date Of Birth", reason: "bad_date" },
    { sheet: "Job Information", record: "EMP-0002", field: "Job Title", reason: "too_long" },
  ],
  held_total: 2,
  learned: { new: 1, waiting: 1, missing: 1, system_id: "sys-sf", modules: ["employee_central"] },
});
/** One kept template: a synthetic cockpit file with one column the dictionary did not resolve. */
let templates: TargetTemplate[] = [{
  id: "tpl-0001", name: "Material cockpit", version: 2, filename: "material_cockpit.xlsx", size_bytes: 48_211,
  coverage: { columns: 5, matched: 4, sheets: [{ name: "Basic Data", table: "MARA", columns: 5, matched: 4, unmapped: [{ header: "Legacy group", id: "Legacy group", label: "Legacy group", mandatory: false }] }] },
  column_map: {}, last_fill_at: "2026-08-03T10:00:00Z", last_fill_version_id: "v-0001", created_by: "u-me", created_at: "2026-08-02T09:00:00Z",
}];
const templateFields = [
  { field: "MARA.MATKL", description: "Material Group", key: false, table_description: "General Material Data" },
  { field: "MARA.MATNR", description: "Material Number", key: true, table_description: "General Material Data" },
];
let seq = 10;
/** One downloaded load file: the S/4HANA migration cockpit file of run mig-0002, in wave 1. */
const loadEvents: LoadEvent[] = [{
  id: "exp-0001", run_id: "mig-0002", export_format: "s4_migration_cockpit", record_count: 42_139, filename: "material_master_cockpit.xlsx",
  exported_at: "2026-08-02T09:30:00Z", exported_by: "u-me", exported_by_label: "Alex Example", modules: ["material_master", "business_partner"],
  wave_id: "wave-1", wave_name: "Wave 1", wave_stage: "mock1", snapshot_kept: true,
}];

/** Load approvals by run. The fixture runs were prepared by someone else, so the signed-in fixture user may decide. */
const loadDecisions: Record<string, { decision: "approved" | "rejected"; at: string; comment: string | null }> = {};
/** The last filled workbook dry-run per run, as migration_runs.staging_filled keeps it; decisions keyed run|sha256. */
const filledChecks: Record<string, { sha256: string; name: string; at: string; tables: Record<string, number>; ok: boolean; checks_failed: number; target_errors: number; target_warnings: number }> = {};
const decision = (d: { decision: "approved" | "rejected"; at: string; comment: string | null } | undefined) => ({
  decision: d?.decision ?? null, decided_by: d ? "u-me" : null, decided_by_label: d ? "Alex Example" : null,
  decided_at: d?.at ?? null, comment: d?.comment ?? null,
});
const loadApproval = (id: string) => {
  const w = filledChecks[id];
  return {
    run_id: id, prepared_by: "u-prep", prepared_by_label: "Pat Preparer", prepared_at: "2026-08-02T09:00:00Z",
    ...decision(loadDecisions[id]),
    workbook: w ? { ...w, uploaded_by: "u-prep", uploaded_by_label: "Pat Preparer", uploaded_at: w.at, ...decision(loadDecisions[`${id}|${w.sha256}`]) } : null,
  };
};

export function migrationRead(path: string, params: Record<string, unknown> = {}): unknown {
  if (path === "/migration/runs") return { runs };
  const sdb = stagingDbWrite("GET", path, {});
  if (sdb !== NONE_MIGRATION) return sdb;
  const lf = loadFamilyRead(path);
  if (lf !== NONE_MIGRATION) return lf;
  const s4 = s4Read(path);
  if (s4 !== NONE_MIGRATION) return s4;
  const cl = cloudRead(path);
  if (cl !== NONE_MIGRATION) return cl;
  if (path === "/migration/load-order") {
    const want = String(params.modules ?? "").split(",").filter(Boolean);
    const all = [
      { module: "material_master", anchor: "MARA", tables: ["MARA", "MARC", "MARD", "MBEW", "MVKE"] },
      { module: "customer_master", anchor: "KNA1", tables: ["KNA1", "KNB1", "KNVV"] },
      { module: "successfactors", anchor: "PER_PERSON", tables: ["PER_PERSON", "EMP_EMPLOYMENT", "EMP_JOB"] },
    ];
    return { objects: all.filter((o) => !want.length || want.includes(o.module)) };
  }
  if (path === "/migration/load-history") return { items: loadEvents, total: loadEvents.length, limit: 50, offset: 0, next_offset: null };
  const m = /^\/migration\/runs\/([^/]+)(\/.+)?$/.exec(path);
  if (m) {
    const r = runs.find((x) => x.id === m[1]);
    if (!r) return NONE_MIGRATION;
    const rest = m[2] ?? "";
    if (rest === "") return { run: r, gap_breakdown: r.id === "mig-0002" ? gaps : gaps.filter((g) => g.module === "material_master" && g.gap_type !== "obsolete_target"), structural_critical: r.id === "mig-0002" ? 2 : 0 };
    if (rest === "/findings") {
      const q = String(params.search ?? "").toLowerCase();
      const items = findings.filter((f) => (!params.module || f.module === params.module) && (!params.gap_type || f.gap_type === params.gap_type) && (!params.severity || f.severity === params.severity) && (!q || JSON.stringify(f).toLowerCase().includes(q)));
      const off = Number(params.offset ?? 0);
      return { total: items.length, items: items.slice(off, off + Number(params.limit ?? 50)) };
    }
    if (rest === "/records") {
      const rows = records.filter((x) => x.status === params.status);
      return { total: params.status === "load_fail" ? r.records_blocked : (r.records_total ?? 0) - (r.records_blocked ?? 0), rows };
    }
    if (rest === "/staging/paths") return stagingPaths(r.dest_system_id);
    const sql = params.path === "hana_sql" ? { path: "hana_sql", rows_sha256: ROWS_SHA, checks: stagingChecks.map((c) => ({ ...c, transport: "sql", defaults: { ERSDA: 212 }, numc_padded: { BSTME: 40 }, numc_not_digits: {}, not_null_blank: {} })) } : {};
    if (rest === "/staging") return params.pack ? { ...stagingReport([]), ...moveCheck(String(params.pack), params.move_object ? String(params.move_object) : undefined), ...sql } : { ...stagingReport([]), ...sql };
    if (rest === "/staging/move-order") return moveOrder(String(params.pack ?? ""), params.move_object ? String(params.move_object) : undefined);
    if (rest === "/staging/reconcile") return { result: stagingRecon[r.id] ?? null };
    if (rest === "/load-approval") return loadApproval(r.id);
    if (rest === "/reconciliation") return r.id === "mig-0002" ? recon : r.id === "mig-0003" ? reconNoTarget : NONE_MIGRATION;
    if (rest === "/reconciliation/records" && r.id === "mig-0002") {
      const rows = reconRecords.filter((x) => (!params.kind || x.kind === params.kind) && (!params.table || x.source_record.startsWith(`${params.table}:`)) && (!params.real_only || !("cause" in x) || x.cause === "real"));
      return { table: params.table ?? null, kind: params.kind ?? null, total: rows.length, capped: true, record_cap: 100, rows };
    }
    if (rest === "/value-candidates") return { target_field: params.target_field, values: [{ source_value: "ZROH", records: 2_904 }, { source_value: "ZFRT", records: 611 }, { source_value: "HALB", records: 4_020 }] };
    return NONE_MIGRATION;
  }
  const pack = /^\/migration\/mapping-packs\/([^/]+)$/.exec(path);
  if (pack) return { pack: pack[1], version: null, body: FIXTURE_PACK_BODY, sha256: "f1x", versions: [], canonical: movePacks.find((p) => p.pack === pack[1])?.canonical ?? "hr", canonical_tables: [] };
  if (path === "/migration/mapping-packs") return { packs: movePacks, canonical: [], models: { hr: [], material: ["material", "material_plant"], finance: ["gl_account", "ar_open_item"], documents: ["purchase_document", "purchase_item"] } };
  const tp = /^\/migration\/templates\/([^/]+)(\/fields)?$/.exec(path);
  if (tp) return tp[2] ? { fields: templateFields } : { module: tp[1], templates: tp[1] === "material_master" ? templates : [] };
  if (path === "/migration/field-map") return { mappings: fieldMap.filter((f) => (!params.module || f.module === params.module) && (!params.dest_system_type || f.dest_system_type === params.dest_system_type)) };
  if (path === "/migration/value-map") return { entries: valueMap.filter((v) => !params.target_field || v.target_field === params.target_field) };
  return NONE_MIGRATION;
}

const stagingChecks = [
  { table: "MARA", staging_table: "/MIGNOW/S_MARA", rows: 4_020, ok: true, columns: ["MATNR", "MTART"], unknown_columns: [], missing_keys: [], blank_keys: {}, too_long: {}, tab_or_newline_values: 0, rows_over_512: 0, target_errors: 0, target_warnings: 12, target_rules: [{ rule: "DDT-FIX-MARA-MTART", records: 12, severity: "medium", message: "MARA.MTART is not a material type of the target (T134)" }] },
  { table: "MARC", staging_table: "/MIGNOW/S_MARC", rows: 9_811, ok: true, columns: ["MATNR", "WERKS"], unknown_columns: [], missing_keys: [], blank_keys: {}, too_long: {}, tab_or_newline_values: 0, rows_over_512: 0, target_errors: 0, target_warnings: 0, target_rules: [] },
];
// ── the staging paths (slice C8): the Cockpit's own file by default, SQL into the SAP HANA staging schema, the legacy module ──
const KBA = "https://userapps.support.sap.com/sap/support/knowledge/en/3588725";
const stagingDbs: Record<string, { host: string; port: number; user: string; schema: string; encrypt: boolean; validate_certificate: boolean } | null> = {
  [S4]: { host: "hana-staging.example.internal", port: 30015, user: "MERIDIAN_STAGING", schema: "MIG_STAGING", encrypt: true, validate_certificate: true },
};
const SYSTEM_NAMES: Record<string, [string, string, string]> = { [S4]: ["S/4HANA quality", "s4hana_onprem", "QAS"], [S4C]: ["S/4HANA Cloud test", "s4hana_cloud", "QAS"], [CNQ]: ["Concur test", "concur", "QAS"] };
function stagingPaths(dest: string | null) {
  const [name, type, env] = dest ? SYSTEM_NAMES[dest] ?? ["Target", "s4hana_onprem", "QAS"] : ["", "", ""];
  const db = dest ? stagingDbs[dest] ?? null : null;
  const cloud = type === "s4hana_cloud";
  const s4 = type === "s4hana_onprem" || cloud;
  const hanaWhy = !dest ? "The run has no target system." : !s4 ? "SAP documents SQL into a remote SAP HANA staging schema for S/4HANA targets only."
    : !db ? `The target has no SAP HANA staging schema yet: set it under Systems (staging database)${cloud ? ", the SAP HANA Cloud schema the Cockpit reaches through SAP_COM_0678." : "."}` : null;
  return {
    default: "cockpit_file" as const, driver_installed: true, staging_db: db,
    target: dest ? { id: dest, name, system_type: type, environment: env } : null,
    paths: [
      { id: "cockpit_file" as const, available: true, reason: null, certifiable: true, writes: false, source: `KBA 3588725: XML or CSV template files fill the staging tables (${KBA})`, interface: null,
        unverified: cloud ? ["The Migrate Your Data template layout was verified on a synthetic template only (api/services/migration/cockpit_templates.py)"] : [] },
      { id: "hana_sql" as const, available: hanaWhy === null, reason: hanaWhy, certifiable: true, writes: true, source: `KBA 3588725: SQL into a remote SAP HANA staging schema (${KBA})`, interface: "hana.staging_schema.sql",
        unverified: [...(cloud ? ["SAP_COM_0678 (Migration Cockpit Integration) is cited from KBA 3588725 by the certification research; its setup steps were not verified"] : []),
          "hdbcli's connection properties encrypt and sslValidateCertificate and Connection.setautocommit are taken from SAP's HANA client reference, not run against SAP HANA here"] },
      { id: "function_module" as const, available: false, reason: "Off: no MERIDIAN_STAGING_LOAD_FUNCTION is configured (legacy, not certifiable).", certifiable: false, writes: true,
        source: "A function module the customer writes: not an SAP-documented way to fill staging tables", interface: "customer.staging_load_function", unverified: [] },
    ],
  };
}
const ROWS_SHA = "9c2e4a7f1b3d5c8e0a6f2b4d7e9c1a3f5b8d0e2c4a6f8b1d3e5c7a9f0b2d4e6a";
function stagingDbOut(sid: string) {
  const db = stagingDbs[sid] ?? null;
  return { id: sid, staging_db: db, has_password: !!db };
}
export function stagingDbWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  const m = /^\/systems\/([^/]+)\/staging-database$/.exec(path);
  if (!m) return NONE_MIGRATION;
  const sid = decodeURIComponent(m[1]);
  if (method === "GET") return stagingDbOut(sid);
  if (method === "DELETE") { stagingDbs[sid] = null; return stagingDbOut(sid); }
  if (method === "PUT") {
    if (!stagingDbs[sid] && !body.password) return refuse("A new staging database needs its password.", 422);
    if (SYSTEM_NAMES[sid]?.[1] === "s4hana_cloud" && (!body.encrypt || !body.validate_certificate)) return refuse("SAP HANA Cloud takes encrypted connections only: keep TLS and certificate validation on.", 422);
    stagingDbs[sid] = { host: String(body.host), port: Number(body.port), user: String(body.user), schema: String(body.schema), encrypt: !!body.encrypt, validate_certificate: !!body.validate_certificate };
    return stagingDbOut(sid);
  }
  return NONE_MIGRATION;
}

function stagingReport(results: unknown[], source: "run" | "filled" = "run") {
  return { checks: stagingChecks, unmatched: [], ok: stagingChecks.every((c) => c.ok), function: "Z_MIG_STAGE_LOAD", results, source, rows_sha256: ROWS_SHA, target_rules: { rules: 1_204, not_run: 3 } };
}
const stagingRecon: Record<string, unknown> = {};

// ── the move slices M1-M5 (move_join): packs with their Cockpit objects, consistency, load order, read-back ──
// Every text is the server's English as scripts/export_move_text.py writes it (lib/v2/i18n/move/en.json), by its id.
const EN = moveEn as Record<string, string>;
const hrPack = (pack: string, source_type: string) => ({ pack, title: EN[`pack.${pack}`], shipped: true, source_type, latest_version: null, canonical: "hr", target: "successfactors", slice: null, objects: [], gaps: [] });
const obj = (target: string, key: string, entities: string[]) => ({ key, name: EN[`object.${target}:${key}`], entities });
const gapsOf = (target: string) => Object.keys(EN).filter((k) => k.startsWith(`gap.${target}.`)).map((k) => ({ key: k.slice(`gap.${target}.`.length), text: EN[k] }));
const movePacks = [
  hrPack("generic_hr_csv", "file"),
  hrPack("sap_hcm_infotypes", "sap"),
  hrPack("sf_to_sf", "sf"),
  { pack: "sap_material", title: EN["pack.sap_material"], shipped: true, source_type: "sap", latest_version: null, canonical: "material", target: "sap_material", slice: "M2",
    objects: [obj("sap_material", "product", ["MARA", "MAKT", "MARM", "MEAN", "MARC", "MARD", "MVKE", "MBEW", "MLAN", "MLGN", "KSSK", "AUSP"])],
    gaps: gapsOf("sap_material") },
  { pack: "sap_finance", title: EN["pack.sap_finance"], shipped: true, source_type: "sap", latest_version: null, canonical: "finance", target: "sap_finance", slice: "M3",
    objects: [obj("sap_finance", "gl_account", ["SKA1", "SKAT", "SKB1", "CSKB"]), obj("sap_finance", "profit_center", ["CEPC"]), obj("sap_finance", "cost_center", ["CSKS", "CSKT"]), obj("sap_finance", "ar_open_item", ["BSID"])],
    gaps: gapsOf("sap_finance") },
  { pack: "sap_documents", title: EN["pack.sap_documents"], shipped: true, source_type: "sap", latest_version: null, canonical: "documents", target: "sap_documents", slice: "M4",
    objects: [obj("sap_documents", "purchase_order", ["EKKO", "EKPO", "EKET", "EKKN"]), obj("sap_documents", "source_list", ["EORD"])],
    gaps: gapsOf("sap_documents") },
];
const pre = (ref: string, entity: string, via_id: string): MovePrerequisite => ({ objects: [ref], names: [EN[`object.${ref}`]], entity, via: EN[via_id], via_id });
const CUSTOMER_PRE = pre("sap_master_data:customer", "bp:customer", "via.sap_finance.BSID.bp:customer");
const GL_PRE = pre("sap_finance:gl_account", "SKA1", "via.sap_finance.BSID.SKA1");
const PC_PRE = pre("sap_finance:profit_center", "CEPC", "via.sap_finance.CSKS.CEPC");
const moveLoaded = ["sap_finance:gl_account"];
function moveOrder(pack: string, object?: string) {
  const o = (ref: string, slice: string, wave: number, prerequisites: MovePrerequisite[]) => {
    const [target, key] = ref.split(":");
    return { ref, target, key, name: EN[`object.${ref}`], slice, wave, prerequisites };
  };
  const objs = [
    o("sap_master_data:customer", "M1", 1, []),
    o("sap_finance:gl_account", "M3", 1, []),
    o("sap_finance:profit_center", "M3", 1, []),
    o("sap_finance:cost_center", "M3", 2, [PC_PRE]),
    o("sap_finance:ar_open_item", "M3", 3, [GL_PRE, CUSTOMER_PRE]),
  ].map((x) => ({ ...x, missing: x.prerequisites.filter((p) => !p.objects.some((r) => moveLoaded.includes(r))) }));
  const target = movePacks.find((p) => p.pack === pack)?.target ?? "sap_finance";
  const ref = object ? `${target}:${object}` : null;
  return { pack, target, objects: objs, entities: ["KNA1", "SKA1", "CEPC", "CSKS", "BSID"], loaded: moveLoaded, object: ref, missing: objs.find((x) => x.ref === ref)?.missing ?? [] };
}
/** A registry entry as move_checks.shape sends it, on synthetic keys. */
function finding(model: string, id: string, f: Pick<MoveFinding, "table" | "level" | "failed" | "checked" | "pass_rate" | "keys" | "severity" | "dimension" | "rule_authority" | "module">): MoveFinding {
  const base = `check.${model}.${id}`;
  const cite = EN[`${base}.source`];
  const MO = "SAP, \"Migration Objects for SAP S/4HANA\" (on-premise 1909), https://help.sap.com/doc/69dd0f1ef0034261ab6e617e0b2beb21/1909.000/en-US/MigrationObjects_OP_EN.pdf";
  return { id, ...f, message: EN[`${base}.message`], message_id: base, message_vars: {}, table_text: EN[`table.${model}.${f.table}`] ?? "", why_it_matters: EN[`${base}.why`], fix: EN[`${base}.fix`], cite,
    source: cite.replace(/\[MO\]( p\.)?/g, (_m, p: string | undefined) => (p ? `${MO}, p.` : MO)).replace("[DDIC]", "Meridian's ECC 6.0 DDIC bundle (sap/dictionaries/ecc6/tables)") };
}
function moveCheck(pack: string, object?: string) {
  const blocking = pack === "sap_finance";
  // the registry's own entries (sap/dictionaries/migration/move_checks.yaml) on synthetic keys
  const findings: MoveFinding[] = blocking
    ? [finding("finance", "not_balanced", { table: "company_code", level: "error", failed: 1, checked: 2, pass_rate: 50, keys: ["1000|EUR"], severity: "critical", dimension: "accuracy", rule_authority: "s4hana_migration", module: "fi_gl" }),
       finding("finance", "balance_from_items", { table: "gl_balance", level: "warning", failed: 3, checked: 12, pass_rate: 75, keys: ["1000|0000140000", "1000|0000160000", "1000|0000191100"], severity: "medium", dimension: "consistency", rule_authority: "s4hana_migration", module: "fi_gl" })]
    : [finding("material", "batch_flag_differs", { table: "material_plant", level: "warning", failed: 2, checked: 40, pass_rate: 95, keys: ["000000000000004711|P100", "000000000000004712|P100"], severity: "medium", dimension: "consistency", rule_authority: "best_practice", module: "material_master" })];
  const errors = findings.filter((f) => f.level === "error").reduce((n, f) => n + f.failed, 0);
  const order = moveOrder(pack, object);
  return {
    ok: stagingChecks.every((c) => c.ok) && !errors,
    move: { pack, target: order.target, object: order.object, consistency_source: "run", missing_prerequisites: order.missing,
      consistency: { checks: findings.length + 4, rows_checked: 180, pass_rate: blocking ? 97.78 : 98.89, evaluated: findings.map((f) => ({ id: f.id, table: f.table, checked: f.checked, failed: f.failed })),
        errors, warnings: findings.filter((f) => f.level !== "error").reduce((n, f) => n + f.failed, 0), not_run: [], findings },
      issues: { status: "written", version_id: "fx-run-1", scope: "fx-ecc", checks: findings.length + 4, failing_records: findings.reduce((n, f) => n + f.keys.length, 0), created: findings.length, reopened: 0, resolved: 0 } },
  };
}

export function migrationWrite(method: string, path: string, body: unknown): unknown {
  const b = (body ?? {}) as Record<string, unknown>;
  const sdb = stagingDbWrite(method, path, b);
  if (sdb !== NONE_MIGRATION) return sdb;
  const lf = loadFamilyWrite(method, path, b);
  if (lf !== NONE_MIGRATION) return lf;
  const s4 = s4Write(method, path, b);
  if (s4 !== NONE_MIGRATION) return s4;
  const cl = cloudWrite(method, path, b);
  if (cl !== NONE_MIGRATION) return cl;
  const pv = /^\/migration\/mapping-packs\/([^/]+)(\/validate)?$/.exec(path);
  if (pv && method === "POST" && pv[2]) return { valid: true, errors: [], warnings: [{ level: "warning", where: "maps hr_export to job", name: "hr_export.division", message: "the source profile has no such column: the field stays blank (source.absent_columns: blank)" }], checked: { source: Boolean(b.columns), target: Boolean(b.target_system_id) }, counts: { errors: 0, warnings: 1 } };
  if (pv && method === "PUT") return { pack: pv[1], version: 1, sha256: "f1x" };
  if (method === "POST" && path === "/migration/analyze") return { run_id: `mig-${++seq}`, task_id: "t-fixture", status: "queued", mode: b.mode, modules: b.modules };
  if (method === "POST" && /^\/migration\/runs\/[^/]+\/reconcile$/.test(path)) return { reconciliation_id: "rec-0002", task_id: "t-fixture", status: "queued" };
  if (method === "POST" && /^\/migration\/runs\/[^/]+\/staging\/load$/.test(path)) {
    const test = b.testrun !== false;
    const ok = stagingChecks.filter((c) => c.ok).map((c) => ({ table: c.staging_table, status: test ? "checked" : "written", rows: test ? 0 : c.rows, messages: [], validation: c }));
    const sql = b.path !== "function_module";
    return { ...stagingReport(ok), ok: stagingChecks.every((c) => c.ok), path: sql ? "hana_sql" : "function_module", rows_sha256: ROWS_SHA,
      ...(test ? {} : { finish: { committed: true, rolled_back: false } }) };
  }
  const sr = /^\/migration\/runs\/([^/]+)\/staging\/(target-rules|filled|filled\/load|reconcile)$/.exec(path);
  if (method === "POST" && sr) {
    const filled = b.filled !== undefined;
    if (sr[2] === "target-rules") return { summary: { rules: 1_204 }, gaps: [], system_id: ECC, staging_tables: 2, mandatory: b.template ? 6 : 0, params: {}, rules: [] };
    if (sr[2] === "filled") {
      const name = b.filled instanceof File ? b.filled.name : "filled.xlsx";
      const rep = stagingReport([], "filled");
      filledChecks[sr[1]] = {
        sha256: "3f9a1c0e7b2d4a6f8e1c3b5d7f9a2c4e6b8d0f1a3c5e7b9d2f4a6c8e0b1d3f5a", name, at: new Date().toISOString(),
        tables: Object.fromEntries(stagingChecks.map((c) => [c.table, c.rows])), ok: stagingChecks.every((c) => c.ok),
        checks_failed: stagingChecks.filter((c) => !c.ok).length, target_errors: 0, target_warnings: 12,
      };
      return { ...rep, workbook: filledChecks[sr[1]] };
    }
    if (sr[2] === "filled/load") {
      const test = b.testrun !== "false";
      const w = filledChecks[sr[1]];
      if (!test && !(w && loadDecisions[`${sr[1]}|${w.sha256}`]?.decision === "approved")) return refuse("No one has approved this workbook yet. A second user approves the file after its dry run; the run's approval does not cover a workbook.");
      return stagingReport(stagingChecks.map((c) => ({ table: c.staging_table, status: test ? "checked" : "written", rows: test ? 0 : c.rows, messages: [] })), "filled");
    }
    const rows = stagingChecks.reduce((n, c) => n + c.rows, 0);
    const move = typeof b.pack === "string" && b.pack ? { pack: b.pack, target: "sap_finance", ok: false, parts: [
      { name: "finance_masters", kind: "masters", records: 212, found: 211, missing: 1, differ: 0, unreadable: {}, rows: [{ entity: "SKA1", key: "KTOPL=SYNC|SAKNR=0000100000", found: false, diff: [] }], notes: [] },
      { name: "finance_totals", kind: "totals", records: 48, found: 48, missing: 0, differ: 1, unreadable: {}, rows: [{ entity: "BSID", key: "BUKRS=1000|HKONT=0000140000|WAERS=EUR", found: true, diff: ["WRBTR", "DMBTR"] }], notes: ["Accounts without line item display have no rows in BSIS."] },
    ] } : null;
    stagingRecon[sr[1]] = { move, summary: { records: rows, found: rows - 4, missing: 4, records_with_diffs: 0, unreadable_tables: {} }, records: [{ record_key: "MATNR=000000000000004711", module: "/MIGNOW/S_MARA", found: false, diff_fields: [] }], records_truncated: false, undo: { items: 0, not_undoable: rows, reasons: ["Loaded through the Migration Cockpit's staging tables."], notes: [] }, not_undoable: [{ reason: "Loaded through the Migration Cockpit's staging tables.", count: rows }], source: filled ? "filled" : "run", by: null, at: new Date().toISOString() };
    return stagingRecon[sr[1]];
  }
  if (method === "POST" && /^\/sap-loads\/staging\/[^/]+\/undo$/.test(path)) return refuse("Nothing of this load can be undone through SAP.");
  const la = /^\/migration\/runs\/([^/]+)\/load-approval$/.exec(path);
  if (method === "POST" && la) {
    const sha = typeof b.workbook_sha256 === "string" ? b.workbook_sha256 : "";
    if (sha && filledChecks[la[1]]?.sha256 !== sha) return refuse("That workbook is not the last one checked on this run: reload the page and decide on the workbook shown.");
    const key = sha ? `${la[1]}|${sha}` : la[1];
    if (loadDecisions[key]) return refuse("This load already has a decision.");
    const comment = typeof b.comment === "string" && b.comment.trim() ? b.comment.trim() : null;
    if (b.decision === "rejected" && !comment) return refuse("A rejection needs a comment.", 422);
    loadDecisions[key] = { decision: b.decision === "rejected" ? "rejected" : "approved", at: new Date().toISOString(), comment };
    return loadApproval(la[1]);
  }
  const ex = /^\/migration\/runs\/([^/]+)\/extract-target$/.exec(path);
  if (method === "POST" && ex) return { job_id: "dl-fixture", version_id: "v-fixture", status: "queued", modules: runs.find((x) => x.id === ex[1])?.modules ?? [] };
  const rd = /^\/migration\/runs\/([^/]+)$/.exec(path);
  if (method === "DELETE" && rd) { runs = runs.filter((x) => x.id !== rd[1]); return {}; }
  const tm = /^\/migration\/templates\/[^/]+\/([^/]+)\/(mapping|check)$/.exec(path);
  if (tm && method === "PUT") {
    const cols = (b.columns ?? {}) as Record<string, string>;
    templates = templates.map((x) => {
      if (x.id !== tm[1] || !x.coverage) return x;
      const sheets = x.coverage.sheets.map((sh) => { const left = sh.unmapped.filter((u) => !cols[`${sh.name}::${u.header}`]); return { ...sh, matched: sh.columns - left.length, unmapped: left }; });
      return { ...x, column_map: { ...x.column_map, ...cols }, coverage: { ...x.coverage, matched: sheets.reduce((n, sh) => n + sh.matched, 0), sheets } };
    });
    const t = templates.find((x) => x.id === tm[1]);
    return { column_map: t?.column_map ?? {}, coverage: t?.coverage };
  }
  if (tm && method === "POST") return { ...fixtureWorkbookReport(), version_id: "v-0001", cleansed: { approved: 3, cells_changed: 3, by_field: { "MARA.MTART": 3 } } };
  if (method === "POST" && path === "/migration/field-map/seed") return { seeded: 0, module: b.module, dest_system_type: b.dest_system_type };
  if (method === "POST" && path === "/migration/field-map") {
    const row = { id: `fm-${++seq}`, module: String(b.module), source_field: String(b.source_field), dest_system_type: String(b.dest_system_type), dest_table: (b.dest_table as string) ?? null, dest_field: (b.dest_field as string) ?? null, value_map: false, origin: "steward", transform_note: (b.transform_note as string) ?? null, is_confirmed: false, source_def: null, target_def: null };
    fieldMap = [...fieldMap, row];
    return row;
  }
  const fm = /^\/migration\/field-map\/([^/]+)$/.exec(path);
  if (fm && method === "PUT") {
    fieldMap = fieldMap.map((f) => (f.id === fm[1] ? { ...f, ...(b as object) } : f));
    return fieldMap.find((f) => f.id === fm[1]);
  }
  if (fm && method === "DELETE") { fieldMap = fieldMap.filter((f) => f.id !== fm[1]); return { deleted: true }; }
  if (method === "PUT" && path === "/migration/value-map") {
    const entries = (b.entries ?? []) as { source_value: string; target_value: string; note?: string }[];
    for (const e of entries) {
      valueMap = [...valueMap.filter((v) => !(v.target_field === b.target_field && v.source_value === e.source_value)),
        { id: `vm-${++seq}`, target_field: String(b.target_field), source_value: e.source_value, target_value: e.target_value, note: e.note ?? null, updated_at: new Date().toISOString(), status: "proposed", proposed_by: "u-me", decided_by: null }];
    }
    return { saved: entries.length, status: "proposed" };
  }
  const vd = /^\/migration\/value-map\/([^/]+)\/decision$/.exec(path);
  if (vd && method === "POST") {
    const e = valueMap.find((v) => v.id === vd[1]);
    if (!e) return refuse("Value map entry not found", 404);
    if (e.status !== "proposed") return refuse("This value map entry is not waiting for a decision");
    if (e.proposed_by === "u-me") return refuse("A different user must approve this value map entry", 403);
    const to = b.decision === "approve" ? "confirmed" : "rejected";
    valueMap = to === "rejected" ? valueMap.filter((v) => v.id !== e.id) : valueMap.map((v) => (v.id === e.id ? { ...v, status: "confirmed", decided_by: "u-me" } : v));
    return { id: e.id, status: to };
  }
  const vm = /^\/migration\/value-map\/([^/]+)$/.exec(path);
  if (vm && method === "DELETE") { valueMap = valueMap.filter((v) => v.id !== vm[1]); return { deleted: true }; }
  return NONE_MIGRATION;
}

/** The generic pack as the editor shows it (fixture mode): one map, enough to edit and to offer columns. */
const FIXTURE_PACK_BODY = {
  pack: "generic_hr_csv", version: 1, title: "Flat HR or payroll export (file or database table) to the canonical HR model",
  source: { type: "file", sheets: ["hr_export"], absent_columns: "blank" }, target: "successfactors",
  maps: [{ to: "job", from: "hr_export", fields: { person_id: "employee_id", valid_from: "effective_date", department: "department", job_title: "job_title" } }],
};

/** A sniffed export (fixture mode): a semicolon file with a title line and day-first dates. */
export function fixtureSniff(name: string) {
  const columns = ["Emp No", "Valid from", "Dept", "Job title"];
  return {
    file: name,
    tables: [{
      profile: { kind: "file" as const, table: name.replace(/\.[^.]+$/, ""), sheet: null, header_row: 2, delimiter: ";", encoding: "cp1252", date_format: "%d.%m.%Y", date_columns: ["Valid from"], keys: [], columns: {} },
      report: { rows: 3, columns, date_cells_unparsed: 0, columns_missing: [], format: "delimited", iso_columns: [], ambiguous_formats: [] },
    }],
  };
}

/** A dry run of a profiled export (fixture mode). */
export function fixtureSourceDryRun(pack: string) {
  return {
    pack, version: null, clean: false,
    validation: { valid: true, counts: { errors: 0, warnings: 1 }, errors: [] },
    entities: { EmpJob: { records: 3, failed: 1, warnings: 0 }, PerPerson: { records: 2, failed: 0, warnings: 0 } },
    errors_by_reason: { "1 record(s) have no value for the required field position": 1 },
    checks_run: ["target $metadata: entity, properties, required fields", "target rules (2 from the destination's catalogue and live values)"],
    not_run: ["reference checks: no pre-flight config diff yet; run the pre-flight first"],
    profiles: { hr_export: { rows: 3, columns: ["employee_id", "effective_date", "department", "job_title"], date_cells_unparsed: 0, columns_missing: [] } },
    canonical_rows: { job: 3, person: 2 },
  };
}

// ── S/4HANA Cloud OData load (slices P2.1 to P2.5), shaped like api/routes/s4_load.py and sf_target_rules.py ──

type S4Doc = { service: string; scenario: string | null; service_path: string | null; metadata_hash: string | null; fetched_at: string | null; version: string | null; sets: number; loadable_sets: number; value_lists_read: number | null; value_list_errors: Record<string, string> };
const s4Docs: S4Doc[] = [
  { service: "ZAPI_TEST_ITEM", scenario: "SAP_COM_0000", service_path: "/sap/opu/odata4/sap/zapi_test_item/0001", metadata_hash: "9c1e", fetched_at: "2026-08-03T07:10:00Z", version: "4.0", sets: 3, loadable_sets: 1, value_lists_read: null, value_list_errors: {} },
];
const s4Item = (id: string, name: string) => ({ ItemID: id, Name: name, Category: "A", Region: "R1" });
const s4Recon: Record<string, unknown> = {};
let s4Loaded: { entity_set: string; record_key: string; operation: string | null; status: string; http_code: number | null; message: string | null; target_key: string | null; updated_at: string | null }[] = [];

// SAP Fieldglass (api/routes/fieldglass_load.py): one synthetic connector, answered for any system id
const fgCols = [{ name: "Code", type: "Text", required: "yes" }, { name: "Name", type: "Text", required: "yes" }, { name: "Active", type: "Yes/No", required: "no" }];
const fgConn = { object: "cost_center", name: "Cost Center Upload", section: "5.18", pages: "1-2", versions: ["API-A-V1.0", "BULK-DELTA-V1.0", "BULK-FULL-V1.0"], predecessors: [], unique: "Code", connector: null as string | null, download: null as string | null, download_standard: "Cost Center Download", version: null as string | null, template: false, columns: fgCols, custom: [], extra: [], missing: [], refusal: "the upload connector name is not set" as string | null };
let fgUploads: { object: string; status: string; records: number; http_code: number | null; message: string | null; file_sha256: string; uploaded_at: string }[] = [];

function fgRead(path: string): unknown {
  if (/^\/systems\/[^/]+\/fieldglass\/connectors$/.test(path)) return { connectors: [fgConn], gaps: ["the Integration Audit Trail has no documented API: per-record results are read back through the download connectors"], catalogue_hash: "fg:1" };
  if (/^\/migration\/runs\/[^/]+\/fieldglass\/uploads$/.test(path)) return { uploads: fgUploads };
  return NONE_MIGRATION;
}

function fgWrite(method: string, path: string, b: Record<string, unknown>): unknown {
  if (method === "PUT" && /^\/systems\/[^/]+\/fieldglass\/connectors\/[^/]+$/.test(path)) {
    fgConn.connector = (b.connector_name as string) || fgConn.connector;
    fgConn.version = (b.version as string) || fgConn.version;
    fgConn.refusal = !fgConn.connector ? "the upload connector name is not set" : !fgConn.version ? "the connector version is not set" : fgConn.version === "BULK-FULL-V1.0" ? "BULK-FULL deletes every record missing from the file" : null;
    return fgConn;
  }
  if (method === "POST" && /^\/systems\/[^/]+\/fieldglass\/target-rules$/.test(path)) return { rules: 6, by_family: { required: 2, max_length: 2, enum: 1, key_unique: 1 }, gaps: [], metadata_hash: "fg:1" };
  const m = /^\/migration\/runs\/([^/]+)\/fieldglass(\/.*)$/.exec(path);
  if (method !== "POST" || !m) return NONE_MIGRATION;
  const id = m[1];
  const recs = (b.records ?? {}) as Record<string, Record<string, unknown>[]>;
  const rows = recs.cost_center ?? [];
  const sha = "5b1f0c9e7a3d2b4f6e8a0c1d3e5f7a9b1c3d5e7f9a1b3c5d7e9f1a3b5c7d9e1f";
  if (m[2] === "/file/read") return { object: "cost_center", records: { cost_center: [{ Code: "CC1", Name: "Stores" }, { Code: "CC2", Name: "Workshop" }] }, unknown_columns: [], records_sha256: sha };
  if (m[2] === "/dry-run") {
    const bad = rows.filter((r) => !r.Name).map((r) => `Code=${String(r.Code)}`);
    filledChecks[id] = { sha256: sha, name: `Fieldglass records: cost_center ${rows.length}`, at: new Date().toISOString(), tables: { cost_center: rows.length }, ok: bad.length === 0, checks_failed: 0, target_errors: bad.length, target_warnings: 0 };
    return { sets: { cost_center: { records: rows.length, errors: bad.length, warnings: 0 } }, records: { cost_center: Object.fromEntries(bad.map((k) => [k, [{ rule: "FGT-REQ-cost_center-Name", severity: "high", message: "Name is required and blank" }]])) }, not_run: {}, ok: bad.length === 0, test_run: "SAP Fieldglass documents no test-run mode for uploads.", records_sha256: sha, order: ["cost_center"] };
  }
  if (m[2] === "/upload") {
    const w = filledChecks[id];
    if (!(w && loadDecisions[`${id}|${w.sha256}`]?.decision === "approved")) return refuse("No one has approved these records yet. A second user approves the exact records after their dry run.");
    fgUploads = [{ object: "cost_center", status: "received", records: rows.length, http_code: 200, message: null, file_sha256: "9e2a", uploaded_at: new Date().toISOString() }];
    return { status: "completed", uploads: fgUploads };
  }
  if (m[2] === "/reconcile") return { summary: { records: rows.length, found: rows.length, missing: 0, records_with_diffs: 0 }, records: [], records_truncated: false, undo: { items: 0, not_undoable: rows.length, reasons: [], notes: [] }, not_undoable: [], source: "fieldglass", by: null, at: new Date().toISOString() };
  return NONE_MIGRATION;
}

function s4Read(path: string): unknown {
  const fg = fgRead(path);
  if (fg !== NONE_MIGRATION) return fg;
  const d = /^\/systems\/([^/]+)\/service-documents$/.exec(path);
  if (d) return d[1] === S4C ? s4Docs : [];
  if (/^\/migration\/runs\/[^/]+\/s4-load\/records$/.test(path)) {
    const counts: Record<string, number> = {};
    for (const r of s4Loaded) counts[r.status] = (counts[r.status] ?? 0) + 1;
    return { counts, records: s4Loaded };
  }
  return NONE_MIGRATION;
}

function s4Write(method: string, path: string, b: Record<string, unknown>): unknown {
  const fg = fgWrite(method, path, b);
  if (fg !== NONE_MIGRATION) return fg;
  const put = /^\/systems\/([^/]+)\/service-documents\/([^/]+)$/.exec(path);
  if (method === "PUT" && put) {
    const doc: S4Doc = { service: decodeURIComponent(put[2]), scenario: (b.scenario as string) || null, service_path: (b.service_path as string) || null, metadata_hash: b.edmx ? "f00d" : null, fetched_at: b.edmx ? new Date().toISOString() : null, version: b.edmx ? "4.0" : null, sets: b.edmx ? 1 : 0, loadable_sets: b.edmx ? 1 : 0, value_lists_read: null, value_list_errors: {} };
    const i = s4Docs.findIndex((x) => x.service === doc.service);
    if (i >= 0) s4Docs[i] = doc; else s4Docs.push(doc);
    return doc;
  }
  if (method === "POST" && /^\/systems\/[^/]+\/service-documents\/refresh$/.test(path)) return { task_id: "t-s4-refresh", status: "queued" };
  if (method === "POST" && /^\/systems\/[^/]+\/service-documents\/value-lists$/.test(path)) {
    for (const x of s4Docs) { x.value_lists_read = 1; x.value_list_errors = {}; }
    return { task_id: "t-s4-values", status: "queued" };
  }
  if (method === "POST" && new RegExp(`^/systems/${S4C}/target-rules$`).test(path)) {
    return { summary: { rules: 14, by_family: { required: 3, max_length: 5, type: 3, enum: 1, value_list: 1, key_unique: 1 } }, gaps: ["field control Item.Note: dynamic (a path); mandatory or read-only per record is judged by the destination only"], params: {}, metadata_hash: "odata:9c1e", generated_at: new Date().toISOString() };
  }
  const m = /^\/migration\/runs\/([^/]+)\/s4-load(\/.*)?$/.exec(path);
  if (method !== "POST" || !m) return NONE_MIGRATION;
  const id = m[1];
  const rest = m[2] ?? "";
  if (rest === "/template/read") {
    return {
      records: { Item: [s4Item("I7", "Hydraulic hose"), s4Item("I8", "Seal kit"), { ItemID: "I9", Name: "Filter", Category: "Z", Region: "R1" }] },
      sets: { Item: { sheet: "Item", rows: 3, cells: 10 } },
      refused: [{ sheet: "Item", row: 6, field: "Name", reason: "The value holds the Excel error #REF!; type the value itself." }],
      skipped: {}, ignored: {}, records_sha256: "7d2e4b9a1c3f5e7a9b1d3f5a7c9e1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f1a3c5e",
    };
  }
  const recs = (b.records ?? {}) as Record<string, Record<string, unknown>[]>;
  const n = Object.values(recs).reduce((k, v) => k + v.length, 0);
  if (rest === "") {
    const sha = "7d2e4b9a1c3f5e7a9b1d3f5a7c9e1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f1a3c5e";
    // a blank Region breaks a required rule (blocking); a category outside the value list is a warning
    const bad = (recs.Item ?? []).filter((r) => !r.Region).map((r) => `ItemID=${String(r.ItemID)}`);
    const warn = (recs.Item ?? []).filter((r) => r.Region && r.Category === "Z").map((r) => `ItemID=${String(r.ItemID)}`);
    filledChecks[id] = { sha256: sha, name: `OData records: Item ${n}`, at: new Date().toISOString(), tables: { Item: n }, ok: bad.length === 0, checks_failed: 0, target_errors: bad.length, target_warnings: warn.length };
    return {
      sets: { Item: { records: n, service: "ZAPI_TEST_ITEM", creatable: true, updatable: true, unknown_properties: [], errors: bad.length, warnings: warn.length } },
      records: { Item: Object.fromEntries([
        ...bad.map((k) => [k, [{ rule: "S4T-REQ-Item-Region", severity: "high", message: "Item.Region is required on insert by the destination and blank" }]]),
        ...warn.map((k) => [k, [{ rule: "S4T-VL-Item-Category", severity: "medium", message: "Item.Category is not a value of CategoryVH.CategoryCode in the destination" }]]),
      ]) },
      not_run: {}, ok: bad.length === 0, records_sha256: sha, test_run: "SAP documents no test-run mode for the released OData APIs of S/4HANA Cloud Public Edition (docs/load/gaps.md R10).",
    };
  }
  if (rest === "/load") {
    const w = filledChecks[id];
    if (!(w && loadDecisions[`${id}|${w.sha256}`]?.decision === "approved")) return refuse("No one has approved these records yet. A second user approves the exact records after their dry run.");
    const rows = Object.entries(recs).flatMap(([set, rs]) => rs.map((r, i) => ({ set, key: r.ItemID ? `ItemID=${String(r.ItemID)}` : `row:${i + 1}`, op: r.ItemID === "I7" ? "update" : "create", status: r.ItemID === "I7" ? "updated" : "created", http_code: r.ItemID === "I7" ? 204 : 201, message: "", target_key: r.ItemID ? `ItemID=${String(r.ItemID)}` : null })));
    s4Loaded = rows.map((r) => ({ entity_set: r.set, record_key: r.key, operation: r.op, status: r.status, http_code: r.http_code, message: r.message, target_key: r.target_key, updated_at: new Date().toISOString() }));
    return { status: "completed", sets: { Item: { created: rows.filter((r) => r.status === "created").length, updated: rows.filter((r) => r.status === "updated").length } }, records: rows, records_truncated: false };
  }
  if (rest === "/reconcile") {
    s4Recon[id] = { summary: { records: n, found: n, missing: 0, records_with_diffs: 1, unreadable_tables: {} }, records: [{ record_key: "ItemID=I8", module: "Item", found: true, diff_fields: ["Name"] }], records_truncated: false, undo: { items: 0, not_undoable: n, reasons: ["An OData load into S/4HANA Cloud has no undo in Meridian yet."], notes: [] }, not_undoable: [], source: "odata", by: null, at: new Date().toISOString() };
    return s4Recon[id];
  }
  return NONE_MIGRATION;
}

// ── SAP Ariba and SAP Concur load (api/routes/cloud_load.py): a Concur target, three UPS users ─────────────────────
const CNQ_SHA = "4c1a9e2b7d3f5a1c9e7b3d5f1a3c5e7b9d1f3a5c7e9b1d3f5a7c9e1b3d5f7a9c";
const ENT = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User";
const cnqUser = (login: string, emp: string, given: string) => ({ userName: login, active: "true", "name.givenName": given, "name.familyName": "Test", "emails.value": login, [`${ENT}:companyId`]: "c-test", [`${ENT}:employeeNumber`]: emp });
let cloudLoaded: { object: string; record_key: string; operation: string | null; status: string; http_code: number | null; message: string | null; target_key: string | null; provision_id: string | null; updated_at: string | null }[] = [];
const cloudRecon: Record<string, unknown> = {};

function cloudRead(path: string): unknown {
  if (!/^\/migration\/runs\/[^/]+\/cloud-load\/records$/.test(path)) return NONE_MIGRATION;
  const counts: Record<string, number> = {};
  for (const r of cloudLoaded) counts[r.status] = (counts[r.status] ?? 0) + 1;
  return { counts, records: cloudLoaded };
}

function cloudWrite(method: string, path: string, b: Record<string, unknown>): unknown {
  if (method === "POST" && new RegExp(`^/systems/${CNQ}/target-rules$`).test(path)) {
    return { summary: { rules: 248, by_family: { required: 30, max_length: 180, enum: 28, format: 10 } }, gaps: [], params: {}, metadata_hash: "layouts:concur-ups4-lib4-emp2021", generated_at: new Date().toISOString() };
  }
  const m = /^\/migration\/runs\/([^/]+)\/cloud-load(\/.*)?$/.exec(path);
  if (method !== "POST" || !m) return NONE_MIGRATION;
  const id = m[1];
  const rest = m[2] ?? "";
  if (rest === "/template/read") {
    return {
      // a file named *bad* holds a user without a family name, which the dry run refuses
      records: { Users: [cnqUser("ann@a.example", "E1", "Ann"), cnqUser("bo@b.example", "E2", "Bo"), { ...cnqUser("cy@c.example", "E3", "Cy"), ...(/bad/.test((b.filled as File | undefined)?.name ?? "") ? { "name.familyName": "" } : {}) }] },
      refused: [{ sheet: "Users", row: 6, field: "userName", reason: "The value holds the Excel error #REF!; type the value itself." }],
      skipped: {}, ignored: {}, records_sha256: CNQ_SHA,
    };
  }
  const recs = (b.records ?? {}) as Record<string, Record<string, unknown>[]>;
  const users = recs.Users ?? [];
  if (rest === "") {
    const bad = users.filter((r) => !r["name.familyName"]).map((r) => `userName=${String(r.userName)}`);
    filledChecks[id] = { sha256: CNQ_SHA, name: `concur records: Users ${users.length}`, at: new Date().toISOString(), tables: { Users: users.length }, ok: bad.length === 0, checks_failed: 0, target_errors: bad.length, target_warnings: 0 };
    return {
      system_type: "concur", sets: { Users: { records: users.length, label: "Users (UPS v4)", unknown_columns: [], errors: bad.length, warnings: 0 } },
      records: { Users: Object.fromEntries(bad.map((k) => [k, [{ rule: "CNQ-REQ-Users-name.familyName", severity: "high", message: "Users (UPS v4): name.familyName is required", family: "required" }]])) },
      not_run: {}, ok: bad.length === 0, records_sha256: CNQ_SHA, order: [], warnings: [],
      route_conflicts: [],
    };
  }
  if (rest === "/load") {
    const w = filledChecks[id];
    if (!(w && loadDecisions[`${id}|${w.sha256}`]?.decision === "approved")) return refuse("No one has approved these records yet. A second user approves the exact records after their dry run.");
    const rows = users.map((r) => ({ set: "Users", key: `userName=${String(r.userName)}`, op: "create", status: r.userName === "bo@b.example" ? "pending" : "created", http_code: 202, message: "", target_key: r.userName === "bo@b.example" ? null : `u-${String(r.userName)}` }));
    cloudLoaded = rows.map((r) => ({ object: r.set, record_key: r.key, operation: r.op, status: r.status, http_code: r.http_code, message: r.message, target_key: r.target_key, provision_id: "p-0001", updated_at: new Date().toISOString() }));
    return { status: "completed", sets: { Users: { created: rows.filter((r) => r.status === "created").length, pending: rows.filter((r) => r.status === "pending").length } }, records: rows, records_truncated: false };
  }
  if (rest === "/reconcile") {
    cloudRecon[id] = { summary: { records: users.length, found: users.length - 1, missing: 0, records_with_diffs: 1, unreadable_tables: {} }, records: [{ record_key: "userName=ann@a.example", module: "Users", found: true, diff_fields: ["name.givenName"] }], records_truncated: false, undo: { items: 0, not_undoable: users.length, reasons: [], notes: [] }, not_undoable: [], source: "concur_api", by: null, at: new Date().toISOString() };
    return cloudRecon[id];
  }
  return NONE_MIGRATION;
}

// ── the load contract's route family (api/routes/loads.py): answered by the destination handlers above ──────────
const LOAD_FAMILY = /^\/runs\/([^/]+)\/load(?:\/([a-z0-9_]+)\/(.+))?$/;
const loadDestinations: Record<string, string> = { [S4C]: "s4hana_cloud", [CNQ]: "concur" };
const loadJobs: Record<string, { job_id: string; run_id: string; destination: string; status: string; result: unknown }> = {};
// the old route each stage of a destination answers through in fixture mode
const oldLoadPath = (id: string, dest: string, stage: string, b: Record<string, unknown> = {}): string | null => {
  // the staging load names the dry run's payload: the workbook's sha256 loads the workbook, else the run's rows
  if (dest === "staging") return stage !== "load" ? null : filledChecks[id]?.sha256 === b.records_sha256 ? `/migration/runs/${id}/staging/filled/load` : `/migration/runs/${id}/staging/load`;
  const base = dest === "fieldglass" ? `/migration/runs/${id}/fieldglass` : ["s4hana_cloud", "btp"].includes(dest)
    ? `/migration/runs/${id}/s4-load` : ["ariba", "concur"].includes(dest) ? `/migration/runs/${id}/cloud-load` : null;
  if (!base) return null;
  if (stage === "dry-run") return dest === "fieldglass" ? `${base}/dry-run` : base;
  if (stage === "load") return dest === "fieldglass" ? `${base}/upload` : `${base}/load`;
  if (stage === "records") return dest === "fieldglass" ? `${base}/uploads` : `${base}/records`;
  if (stage === "reconcile") return `${base}/reconcile`;
  return null;
};

function loadFamilyRead(path: string): unknown {
  const m = LOAD_FAMILY.exec(path);
  if (!m) return NONE_MIGRATION;
  const [, id, dest, stage] = m;
  if (!dest) {
    const run = runs.find((r) => r.id === id);
    const d = run?.dest_system_id ? loadDestinations[run.dest_system_id] ?? null : null;
    return { run_id: id, system_type: d, destination: d, destinations: [] };
  }
  const job = /^jobs\/(.+)$/.exec(stage);
  if (job) return loadJobs[decodeURIComponent(job[1])] ?? refuse("No such load job.", 404);
  const old = oldLoadPath(id, dest, stage);
  if (!old || stage !== "records") return NONE_MIGRATION;
  const got = migrationRead(old) as Record<string, unknown>;
  if (dest === "fieldglass") return { counts: {}, records: [], files: (got as { uploads: unknown[] }).uploads };
  const rows = (got.records ?? []) as Record<string, unknown>[];
  return { counts: got.counts, records: rows.map((r) => ({ destination: dest, object: r.entity_set ?? r.object, record_key: r.record_key, operation: r.operation, status: r.status, http_code: r.http_code, message: r.message, target_key: r.target_key, provision_id: r.provision_id ?? null, payload_sha256: null, file_sha256: null, updated_at: r.updated_at })) };
}

function loadFamilyWrite(method: string, path: string, b: Record<string, unknown>): unknown {
  const m = LOAD_FAMILY.exec(path);
  if (!m || method !== "POST" || !m[2]) return NONE_MIGRATION;
  const [, id, dest, stage] = m;
  const old = oldLoadPath(id, dest, stage, b);
  if (!old) return refuse(`The ${stage} stage of ${dest} runs elsewhere.`, 409);
  const got = migrationWrite("POST", old, dest === "staging" ? { ...b, testrun: old.endsWith("filled/load") ? "false" : false } : b);
  if (stage !== "load") return got;
  // the worker's job, already finished: a fixture has no queue
  const job = { job_id: `job-${Object.keys(loadJobs).length + 1}`, run_id: id, destination: dest, status: String((got as { status?: string }).status ?? "completed"), result: got };
  loadJobs[job.job_id] = job;
  return job;
}
