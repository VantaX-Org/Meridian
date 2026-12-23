/** Field actions, usage, exclusions and fix-after-create fixtures, shaped like api/routes/field_usage.py. */
import type { Exclusion, FieldAction, FieldRole, FieldUsage, FixPattern } from "../field-usage";

export const NONE_FIELD_USAGE = Symbol("not a field usage path");

const R = (...c: string[]): FieldRole[] => c.map((role_class, i) => ({ role_class, user_type: "dialog", events: 100 - i * 40 }));
const EV = { run_id: "ev-1", date: "2026-12-21", from: "2024-12-18" };
const act = (o: Partial<FieldAction>): FieldAction => ({ tcode: "MM02", table: "MARA", field: "MEINS", action: "change", l5_id: "L5-MM-020", l4_id: "L4-MM-02", events: 410, records: 380, users: 6, roles: R("MM_CLERK", "(small group)"), first_at: "2026-01-12", last_at: "2026-12-14", in_dictionary: true, ...o });
const seedActions = (): FieldAction[] => [
  act({}), act({ field: "MATKL", events: 1_900, records: 1_500, users: 11, roles: R("MM_CLERK", "MM_LEAD") }),
  act({ tcode: "MM01", field: "KEY", action: "create", events: 640, records: 640, users: 8, roles: R("MM_CLERK") }),
  act({ tcode: "SE16N", field: "BRGEW", l5_id: null, l4_id: null, events: 12, records: 12, users: 1, roles: R("(unknown)") }),
  act({ tcode: "MM06", field: "KEY", action: "delete", events: 4, records: 4, users: 1, roles: R("(small group)"), l5_id: "L5-MM-030" }),
];
const usage = (field: string, o: Partial<FieldUsage>): FieldUsage => ({
  module: "material_master", table: "MARA", field, state: "used", write_events: 410, write_objects: 380, writers: [{ tcode: "MM02", l5_id: "L5-MM-020", events: 410, last_at: "2026-12-14" }], readers: ["L5-MM-020"], write_steps: 2, read_steps: 3, last_write_at: "2026-12-14", total_rows: 120_000, filled_rows: 118_000, fill_rate: 0.98,
  distinct_values: 40, rule_count: 4, excluded: false, exclusion: null, ...o,
});
const exclusion = (id: string, table: string, field: string, reason: Exclusion["reason"], status: Exclusion["status"] = "pending"): Exclusion => ({
  id, system_id: "sys-ecc", module: "material_master", table, field, reason, evidence: { filled_rows: 0, total_rows: 120_000, months: 12 }, status, decided_by_label: status === "approved" ? "Aisha Dlamini" : null, decided_at: null, decision_note: status === "approved" ? "Not used by any plant." : null,
});
const seedUsage = (): FieldUsage[] => [
  usage("MEINS", {}), usage("MATKL", { state: "written_not_read", read_steps: 0, rule_count: 0 }),
  usage("BRGEW", { state: "filled_never_changed", write_events: 0, write_steps: 0, last_write_at: null, distinct_values: 1, fill_rate: 0.4, filled_rows: 48_000 }),
  usage("ZZOLD01", { state: "unused", write_events: 0, write_steps: 0, read_steps: 0, last_write_at: null, filled_rows: 0, fill_rate: 0, rule_count: 0, distinct_values: 0 }),
  usage("ZZNEW02", { state: "unknown", total_rows: null, filled_rows: null, fill_rate: null, distinct_values: null }),
];
const pattern = (o: Partial<FixPattern>): FixPattern => ({
  objectclas: "KRED", table: "LFA1", field: "SPRAS", pattern: "blank_then_filled", value_old: null, value_new: "E", records: 214, created_in_window: 900, left_unfixed: 37, median_days: 3, same_user_share: 0.2,
  by_role: { AP_CLERK: 150, "(small group)": 64 }, tcode_create: "XK01", tcode_change: "XK02", sample_keys: ["LIFNR=0000100001", "LIFNR=0000100002"], proposal_id: "lp-1", days_window: 14, window_months: 12, ...o,
});

let exclusions: Exclusion[] = [exclusion("ex-1", "MARA", "ZZOLD01", "never_filled"), exclusion("ex-2", "MARA", "BRGEW", "never_changed_one_value")];
export const resetFieldUsageFixture = () => { exclusions = [exclusion("ex-1", "MARA", "ZZOLD01", "never_filled"), exclusion("ex-2", "MARA", "BRGEW", "never_changed_one_value")]; };
const exOf = (f: string) => exclusions.find((e) => e.field === f && e.status !== "rejected" && e.status !== "withdrawn") ?? null;
const withEx = (u: FieldUsage): FieldUsage => { const e = exOf(u.field); return { ...u, exclusion: e, excluded: e?.status === "approved" }; };

export function fieldUsageRead(path: string, p: Record<string, unknown> = {}): unknown {
  if (/^\/systems\/[^/]+\/field-actions$/.test(path)) {
    const items = seedActions().filter((a) => (p.outside_model ? a.l5_id === null : p.l5_id ? a.l5_id === p.l5_id : p.tcode ? a.tcode === p.tcode : p.table ? a.table === p.table : true) && (!p.field || a.field === p.field));
    return { evidence: EV, items, next: null };
  }
  if (/^\/systems\/[^/]+\/field-usage$/.test(path)) {
    const all = seedUsage().map(withEx);
    const items = all.filter((u) => !p.state || u.state === p.state);
    const counts: Record<string, number> = {};
    all.forEach((u) => { counts[u.state] = (counts[u.state] ?? 0) + 1; });
    return { evidence: EV, items, next: null, counts };
  }
  const one = /^\/systems\/[^/]+\/field-usage\/([^/]+)\/([^/]+)$/.exec(path);
  if (one) { const u = seedUsage().find((x) => x.field === decodeURIComponent(one[2])); return u ? { ...withEx(u), writers: [{ tcode: "MM02", l5_id: "L5-MM-020", events: 410, last_at: "2026-12-14" }], readers: ["L5-MM-040"], actions: seedActions().filter((a) => a.field === u.field) } : NONE_FIELD_USAGE; }
  if (/^\/systems\/[^/]+\/field-exclusions$/.test(path)) return { items: exclusions.filter((e) => e.status === (p.status ?? "pending")) };
  if (/^\/systems\/[^/]+\/fix-after-create$/.test(path)) return { evidence: EV, items: [pattern({}), pattern({ table: "KNA1", field: "KTOKD", pattern: "value_corrected", value_old: "Z001", value_new: "Z002", records: 88, left_unfixed: null, tcode_create: "XD01", tcode_change: "XD02", proposal_id: "lp-2" })], next: null };
  return NONE_FIELD_USAGE;
}
export function fieldUsageWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  if (method === "POST" && /^\/systems\/[^/]+\/field-exclusions\/propose$/.test(path)) return { proposed: 2, refreshed: 0, skipped_reason: null };
  if (method === "POST" && path === "/field-exclusions/decide") {
    const ids = (body.ids as string[]) ?? [];
    exclusions = exclusions.map((e) => (ids.includes(e.id) ? { ...e, status: body.decision === "approve" ? "approved" : "rejected", decision_note: String(body.note ?? ""), decided_by_label: "Aisha Dlamini" } : e));
    return { updated: ids.length, skipped: [] };
  }
  return NONE_FIELD_USAGE;
}
