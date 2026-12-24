/** Decision ledger and decision review fixtures, shaped like api/routes/ledger.py and decision_reviews.py. Resolving a review changes the fixture. */
import type { CarryForward, LedgerRow, Review, ReviewSummary } from "../ledger";

export const NONE_LEDGER = Symbol("not a ledger path");

const ago = (days: number) => new Date(Date.now() - days * 86_400_000).toISOString();
const base = (n: number, decision: LedgerRow["decision"], o: Partial<LedgerRow>): LedgerRow => ({
  seq: n, decision, origin: "steward", reason: null, module: "material_master", check_id: "MM-BUOM-001", grain: "MARA", record_key: "MATNR=100200",
  field_set: ["MARA.MEINS"], field: null, value_before: null, value_after: null, note: null, anchored: true, snapshot_version_id: "b0600000-0000-4000-8000-000000000006",
  rule_hash: "9f2c41d0", actor_label: "Demo steward", approver_label: null, decided_at: ago(10 - n), row_hash: `h${n}`.padEnd(16, "0"), ...o,
});
const TRAIL: LedgerRow[] = [
  base(1, "fix_value", { origin: "approval", field: "MARA.MEINS", value_before: "PCE", value_after: "EA", approver_label: "Aisha Dlamini", reason: "steward", note: "Base unit per the item master.", anchored: false }),
  base(2, "withdraw", { origin: "steward", note: "Sent back for another look." }),
  base(3, "waive", { reason: "accepted_risk", note: "Accepted until the plant migrates." }),
  base(4, "reopen", { origin: "input_changed", actor_label: "system", note: "The judged values changed since this was signed off." }),
  base(5, "reject", { origin: "carry", actor_label: "system", reason: "false_positive" }),
];

const seed = (): Review[] => [
  { id: "rv-1", kind: "input_changed", status: "open", module: "material_master", check_id: "MM-BUOM-001", rule_message: "Base unit of measure is not in the allowed list", grain: "MARA", record_key: "MATNR=100200", decision: "reject", decided_at: ago(9), decided_by: "Demo steward",
    before_values: { "MARA.MEINS": "EA" }, after_values: { "MARA.MEINS": "KGM" }, changed_fields: ["MARA.MEINS"], timing: null, match: null, changed_by: null, changed_tcode: null, changed_at: null, change_count: null, version_id: "b0600000-0000-4000-8000-000000000006", issue_id: "is-1", created_at: ago(1) },
  { id: "rv-2", kind: "input_changed", status: "open", module: "business_partner", check_id: "BP-ADDR-004", rule_message: "Region does not match the postal code", grain: "ADRC", record_key: "PARTNER=300017", decision: "waive", decided_at: ago(14), decided_by: "Pieter Naidoo",
    before_values: { "ADRC.REGION": "GP", "ADRC.POST_CODE1": "2000" }, after_values: { "ADRC.REGION": "WC", "ADRC.POST_CODE1": "2000" }, changed_fields: ["ADRC.REGION"], timing: null, match: null, changed_by: null, changed_tcode: null, changed_at: null, change_count: null, version_id: "b0600000-0000-4000-8000-000000000006", issue_id: "is-2", created_at: ago(1) },
  { id: "rv-3", kind: "source_edit", status: "open", module: "material_master", check_id: "MM-GRP-002", rule_message: "Material group is blank", grain: "MARA", record_key: "MATNR=100207", decision: "reject", decided_at: ago(6), decided_by: "Demo steward",
    before_values: null, after_values: null, changed_fields: ["MARA.MATKL"], judged_field_changed: true, timing: "after_decision", match: "record", changed_by: "SAPUSER42", changed_tcode: "MM02", changed_at: ago(3), change_count: 2, version_id: "b0600000-0000-4000-8000-000000000006", issue_id: "is-3", created_at: ago(2) },
  { id: "rv-4", kind: "source_edit", status: "open", module: "material_master", check_id: "MM-BUOM-001", rule_message: "Base unit of measure is not in the allowed list", grain: "MARA", record_key: "MATNR=100209", decision: "waive", decided_at: ago(5), decided_by: "Aisha Dlamini",
    before_values: null, after_values: null, changed_fields: [], judged_field_changed: null, timing: "before_decision", match: "object", changed_by: null, changed_tcode: null, changed_at: null, change_count: null, version_id: "b0600000-0000-4000-8000-000000000006", issue_id: "is-4", created_at: ago(2) },
];
let reviews = seed();
export const resetLedgerFixture = () => { reviews = seed(); };

const CARRY: CarryForward = { mode: "shadow", considered: 42, carried: 31, reapplied: 4, reopened: 2, anchored: 38, unanchored: 4, rule_changed: 1, ledger_seq_at: 5 };
const summary = (): ReviewSummary => {
  const open = reviews.filter((r) => r.status === "open");
  return { open: { input_changed: open.filter((r) => r.kind === "input_changed").length, source_edit: open.filter((r) => r.kind === "source_edit").length }, mine: open.filter((r) => r.decided_by === "Demo steward").length, shadow: reviews.filter((r) => r.status === "shadow").length, oldest_at: open.length ? open[0].created_at : null };
};

export function ledgerRead(path: string, params: Record<string, unknown> = {}): unknown {
  if (path === "/ledger/head") return { last_seq: TRAIL.length, last_hash: "c0ffee".padEnd(64, "0"), anchored_seq: TRAIL.length - 1, anchored_at: ago(1) };
  const rec = /^\/ledger\/records\/([^/]+)\/(.+)$/.exec(path);
  if (rec) {
    const key = decodeURIComponent(rec[2]);
    return { items: key === "MATNR=100200" ? TRAIL : [] };
  }
  const cf = /^\/ledger\/carry-forward\/([^/]+)$/.exec(path);
  if (cf) {
    if (decodeURIComponent(cf[1]).endsWith("000000000001")) throw Object.assign(new Error("not_found"), { status: 404, response: { status: 404, data: { detail: "not_found" } } });
    return CARRY;
  }
  if (path === "/decision-reviews/summary") return summary();
  if (path === "/decision-reviews") {
    const status = String(params.status ?? "open");
    const items = reviews.filter((r) => r.status === status && (!params.kind || r.kind === params.kind) && (!params.module || r.module === params.module) && (params.mine !== true || r.decided_by === "Demo steward") && (params.judged === undefined || r.judged_field_changed === params.judged));
    return { items, next: null, total: items.length };
  }
  return NONE_LEDGER;
}

export function ledgerWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  if (method !== "POST" || path !== "/decision-reviews/resolve") return NONE_LEDGER;
  const ids = new Set((body.ids as string[]) ?? []);
  const action = String(body.action);
  const status = action === "confirm" ? "confirmed" : action === "revise" ? "revised" : "dismissed";
  const skipped: { id: string; reason: string }[] = [];
  let updated = 0;
  reviews = reviews.map((r) => {
    if (!ids.has(r.id)) return r;
    if (r.status !== "open" || (action === "dismiss" && r.kind !== "source_edit")) { skipped.push({ id: r.id, reason: "not_open" }); return r; }
    updated += 1;
    return { ...r, status };
  });
  return { updated, skipped };
}
