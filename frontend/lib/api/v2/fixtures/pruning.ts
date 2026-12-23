/** Dormant record fixtures, shaped like api/routes/pruning.py. */
import type { DormantCandidate } from "../pruning";

export const NONE_PRUNING = Symbol("not a pruning path");

const cand = (id: string, o: Partial<DormantCandidate>): DormantCandidate => ({
  id, object: "vendor", level: "record", table: "LFA1", object_id: `0000${id.replace(/\D/g, "").padStart(6, "0")}`, org_key: "", created_on: "2019-03-02", last_activity_at: "2024-06-11", last_activity_kind: "purchase_order",
  open_documents: 0, blockers: {}, not_checked: [], flagged: false, eligible: true, status: "candidate", decided_by_label: null, decision_note: null, batch_id: null, ...o,
});
const seed = (): DormantCandidate[] => [
  cand("d1", {}), cand("d2", { object: "material", table: "MARA", not_checked: ["goods_movements"] }),
  cand("d3", { open_documents: 4, eligible: false, blockers: { ap_open_item: { documents: 4, by_currency: { EUR: 1_200 } } } }),
  cand("d4", { status: "proposed" }), cand("d5", { status: "approved" }),
];
let rows = seed();
export const resetPruningFixture = () => { rows = seed(); };

export function pruningRead(path: string, p: Record<string, unknown> = {}): unknown {
  if (/^\/systems\/[^/]+\/dormant$/.test(path)) {
    const items = rows.filter((r) => (!p.object || r.object === p.object) && (!p.status || r.status === p.status) && (p.eligible === undefined || r.eligible === (p.eligible === true || p.eligible === "true")));
    const by: Record<string, { eligible: number; blocked: number; total: number }> = {};
    rows.forEach((r) => { const b = (by[r.object] ??= { eligible: 0, blocked: 0, total: 0 }); b.total += 1; if (r.eligible) b.eligible += 1; else b.blocked += 1; });
    return { evidence: { run_id: "ev-1", date: "2026-12-21", from: "2024-12-18" }, items, next: null, counts: { by_object: by, eligible: rows.filter((r) => r.eligible).length, blocked: rows.filter((r) => !r.eligible).length, total: rows.length, months: 24 } };
  }
  return NONE_PRUNING;
}
export function pruningWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  if (method !== "POST") return NONE_PRUNING;
  const ids = (body.ids as string[]) ?? [];
  if (path === "/dormant/propose") { rows = rows.map((r) => (ids.includes(r.id) && r.eligible ? { ...r, status: "proposed" } : r)); return { proposed: ids.length, skipped: [] }; }
  if (path === "/dormant/decide") { rows = rows.map((r) => (ids.includes(r.id) ? { ...r, status: body.decision === "approve" ? "approved" : "rejected", decision_note: String(body.note ?? "") } : r)); return { updated: ids.length, skipped: [] }; }
  if (path === "/dormant/draft-batch") return { batch_id: "B-900", items: ids.length };
  return NONE_PRUNING;
}
