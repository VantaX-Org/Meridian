export const SRC = "a1b2c3d4-0001-4000-8000-000000000001";
export const TGT = "a1b2c3d4-0002-4000-8000-000000000002";
export const summary = { material: { keys: 100, free: 60, same_object: 20, different_object: 15, duplicate_of: 5, range_state: { fits_external: 0, in_internal_issued: 0, in_internal_ahead: 3, outside_all: 2, unchecked_by_config: 0, unresolved: 0 }, needs_decision: 4, base_unit_differs: 7 } };
export const run = (o: Record<string, unknown> = {}) => ({
// i18n-ignore: test data
  id: "kr-1", scenario_id: "ks-1", status: "done", inputs: null, summary, result_sha256: "ab", error: null, requested_by_label: "Demo steward", created_at: "2026-12-01T10:00:00Z", finished_at: "2026-12-01T10:05:00Z",
  ranges: [
    { object: "material", NRRANGENR: "01", EXTERNIND: null, FROMNUMBER: "000000000000000001", TONUMBER: "000000000099999999", issued_to: "000000000000090250", left: 9909749, rate: 420, rate_basis: "created_dates", months_left: 8, incoming: 380, left_after: 100, months_left_after: 20, overlaps: [{ source_system_id: SRC, source_range: "01", source_extern: false, source_issued_to: 41000, target_issued_to: 90250, from: 1, to: 50000 }] },
    { object: "customer", NRRANGENR: "02", EXTERNIND: null, FROMNUMBER: "300000", TONUMBER: "309999", issued_to: "309420", left: 579, rate: null, rate_basis: null, months_left: null, incoming: 0, left_after: null, months_left_after: null, overlaps: [] },
  ],
  // i18n-ignore: test data
  segments: { objects: { [`material:${SRC}`]: { tables: [{ table: "MARC", both: 10, source_only: 2, target_only: 3, fields: [{ field: "MARC.DISMM", differing: 4 }], comparable: true, reason: null }, { table: "MBEW", both: 0, source_only: 0, target_only: 0, fields: [], comparable: false, reason: "The plants are valued in different company codes, so valuation data is not compared" }] } } },
  coverage: { tables_missing: [{ system_id: SRC, table: "MARD", object: "material" }], ranges_unresolved: [{ object: "material", system_id: SRC, group_value: "ZRAW" }], identity_fields_missing: [], nriv_not_read: [] }, ...o,
});
export const scenario = (o: Record<string, unknown> = {}) => ({
// i18n-ignore: test data
  id: "ks-1", name: "Plant merge wave 1", kind: "system", status: "forecast", target: { system_id: TGT, version_id: null, org: null }, sources: [{ system_id: SRC }], objects: ["material", "customer"],
  agreed_by_label: null, agreed_at: null, created_at: "2026-12-01T09:00:00Z", latest_run: run(), ...o,
});
export const collision = (key: string, o: Record<string, unknown> = {}) => ({
  source_system_id: SRC, source_key: key, group_value: "ROH", class: "different_object", target_key: key, evidence: "identity_fields", fields_compared: 4, fields_equal: 1, range_state: "in_internal_issued",
  reached_in_months: null, strategy: "offset", proposed_target_key: `9${key}`, needs_decision: false, override: null, ...o,
});
export const rule = (id: string, o: Record<string, unknown> = {}) => ({ id, object: "material", source_system_id: SRC, group_value: "ROH", strategy: "offset", params: { offset: 1000000 }, basis: { records: 50, collisions: 5 }, status: "proposed", proposed_by_label: "system", decided_by_label: null, ...o });
