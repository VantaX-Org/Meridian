/** Record contract fixtures, shaped like api/routes/contract_breaches.py (Wave 5 spec 9.4). Contract ct-1 has violations; every other contract has none. */
import type { ContractRecordRun, RecordSummary, RecordViolation } from "../record-contracts";

export const NONE_RECORD_CONTRACTS = Symbol("not a record contract path");
const ago = (d: number) => new Date(Date.now() - d * 86_400_000).toISOString();
const v = (n: number, o: Partial<RecordViolation>): RecordViolation => ({
  id: `rv-${n}`, clause_id: "cl-1", clause_reading: "Flags a material when Material Group (MARA.MATKL) is empty.", table_name: "MARA", record_key: `MATNR=${String(300 + n).padStart(18, "0")}`, op: "update", field: "MATKL", field_values: { "MARA.MATKL": "" },
  changed_by: "JSMITH", changed_tcode: "MM02", changed_at: ago(1), status: "open", first_version: "v-fixture-2", last_version: "v-fixture-2", first_seen_at: ago(1), ...o,
});
let rows: RecordViolation[] = [];
export const resetRecordContractsFixture = () => { rows = [v(1, {}), v(2, { changed_by: null, changed_tcode: null, changed_at: null }), v(3, { clause_id: "cl-2", clause_reading: "Base unit of measure must be one of the allowed values.", field: "MEINS", field_values: { "MARA.MEINS": "XX" } }), v(4, { status: "waived" })]; };
resetRecordContractsFixture();
const run: ContractRecordRun = { id: "crr-1", version_id: "v-fixture-2", finished_at: ago(1), checked: 1_840, violations: 3, new: 2, resolved: 1, not_compared: ["MARC"] };
const summary = (): RecordSummary => ({ open: rows.filter((r) => r.status === "open").length, by_clause: [{ clause_id: "cl-1", reading: "Material Group is set", open: rows.filter((r) => r.status === "open" && r.clause_id === "cl-1").length }, { clause_id: "cl-2", reading: "Base unit is allowed", open: rows.filter((r) => r.status === "open" && r.clause_id === "cl-2").length }], last_run: run, not_compared: run.not_compared, new_last_run: 2, resolved: 1 });

export function recordContractsRead(path: string, params: Record<string, unknown> = {}): unknown {
  const m = /^\/contracts\/([^/]+)\/records(\/summary|\/runs)?$/.exec(path);
  if (!m) return NONE_RECORD_CONTRACTS;
  const mine = m[1] === "ct-1";
  if (m[2] === "/summary") return mine ? summary() : { open: 0, by_clause: [], last_run: null, not_compared: [] };
  if (m[2] === "/runs") return { items: mine ? [run] : [] };
  const list = mine ? rows.filter((r) => (!params.status || r.status === params.status) && (!params.clause || r.clause_id === params.clause)) : [];
  return { items: list, next: null, total: list.length };
}

export function recordContractsWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  if (method === "POST" && /^\/contracts\/[^/]+\/records\/resolve$/.test(path)) {
    const ids = (body.ids ?? []) as string[];
    if (body.action === "waive" && !String(body.note ?? "").trim()) throw Object.assign(new Error("A waive needs a note."), { status: 422, response: { status: 422, data: { detail: "A waive needs a note." } } });
    rows = rows.map((r) => (ids.includes(r.id) ? { ...r, status: body.action === "waive" ? "waived" : "open" } : r));
    return { updated: ids.length };
  }
  if (method === "POST" && /^\/contracts\/[^/]+\/records\/backfill$/.test(path)) return { job_id: "job-rc" };
  if (method === "POST" && path === "/contracts/records/validate") return { errors: [], clauses: [{ id: "cl-1", rule_id: "MM142", check_class: "null_check", reading: "Flags a material when Material Group (MARA.MATKL) is empty." }] };
  return NONE_RECORD_CONTRACTS;
}
