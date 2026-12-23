/** Blast radius fixtures, shaped like api/routes/blast.py. Batch B-238 and any id holding ENFORCE are checked under an enforcing gate. A record or batch whose id holds NONE has no open document; one holding UNKNOWN cannot be checked. */
import type { Assessment, BlastKind, MergeRequest } from "../blast";

export const NONE_BLAST = Symbol("not a blast path");

const EV = { run_id: "ev-1", date: "2026-12-21", from: "2024-12-18" };
/** The evidence of a record view and a document page: the window start is `doc_from`. */
const REC_EV = { run_id: EV.run_id, date: EV.date, doc_from: EV.from, stale: false };
const kinds = (): BlastKind[] => [
  { kind: "ap_open_item", label: "Open payables", status: "ok", documents: 12, by_currency: { EUR: 48_250.5, ZAR: 120_000 }, oldest_date: "2026-09-01", next_due_date: "2026-12-30", flags: { due_in_window: 7 } },
  { kind: "po_open_item", label: "Open purchase orders", status: "ok", documents: 5, by_currency: { EUR: 9_900 }, oldest_date: "2026-10-12", next_due_date: null },
  { kind: "stock", label: "Stock", status: "ok", documents: 3, by_currency: null, oldest_date: null, next_due_date: null },
];
const risks = () => [{ code: "bank_change_before_payment", level: "second_approver" as const, records: 3, documents: 12, by_currency: { EUR: 48_250.5 }, by_kind: { ap_open_item: { documents: 12 } }, sample: ["LIFNR=0000100001"] }];
/** As the API stores it: a map from kind id to its figures (a record view returns the list). */
const kindMap = (): Assessment["kinds"] => Object.fromEntries(kinds().map(({ kind, ...v }) => [kind, v]));
const assessment = (subjectKind: Assessment["subject_kind"], id: string): Assessment => {
  const none = id.includes("NONE");
  const unknown = id.includes("UNKNOWN");
  const enforce = id.includes("ENFORCE") || id === "B-238";
  return {
    id: `as-${id}`, subject_kind: subjectKind, subject_id: id, level: none ? "none" : unknown ? "unknown" : "second_approver", gate: enforce ? "enforce" : "warn",
    second_approver_required: !none && !unknown && enforce, records: 14, kinds: none || unknown ? {} : kindMap(), risks: none || unknown ? [] : risks(), evidence: unknown ? null : EV,
    computed_at: "2026-12-22T08:00:00Z",
  };
};
const request = (id: string): MergeRequest => ({
  id, match_score_id: "ms-1", domain: "business_partner", survivor_key: "LIFNR=0000100001", merged_key: "LIFNR=0000100002", reason: "Same tax number and bank account", status: "pending",
  requested_by_label: "Thabo Mokoena", decided_by_label: null, decision_note: null, created_at: "2026-12-22T07:00:00Z", decided_at: null, expires_at: "2026-12-29T07:00:00Z", assessment: assessment("merge", id),
});
let requests: MergeRequest[] = [request("mr-1")];
export const resetBlastFixture = () => { requests = [request("mr-1")]; };

export function blastRead(path: string, p: Record<string, unknown> = {}): unknown {
  const rec = /^\/blast\/records\/(.+)$/.exec(path);
  if (rec) {
    const none = decodeURIComponent(rec[1]).includes("NONE");
    return { evidence: REC_EV, level: none ? "none" : "second_approver", kinds: none ? [] : kinds(), not_checked: none ? [] : ["goods_movements"] };
  }
  if (path === "/blast/documents") {
    const after = p.after ? 1 : 0;
    return { evidence: REC_EV, items: [{ doc_key: "5100000007", currency: "EUR", items: 1, date: "2026-10-03", due_date: "2026-11-02", amount: 4_200.25, follow_on: null, cursor: "5100000007\u001fEUR" }, { doc_key: "5100000008", currency: "ZAR", items: 2, date: "2026-10-09", due_date: null, amount: 880, follow_on: null, cursor: "5100000008\u001fZAR" }], next: after ? null : "2" };
  }
  const a = /^\/blast\/assessments\/([^/]+)\/(.+)$/.exec(path);
  if (a) return assessment(decodeURIComponent(a[1]) as Assessment["subject_kind"], decodeURIComponent(a[2]));
  if (path === "/merge-requests") return { items: requests.filter((r) => r.status === (p.status ?? "pending")) };
  return NONE_BLAST;
}
export function blastWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  if (method === "POST" && path === "/blast/assess") return assessment(body.subject_kind as Assessment["subject_kind"], String(body.subject_id));
  const d = /^\/merge-requests\/([^/]+)\/(approve|reject)$/.exec(path);
  if (method === "POST" && d) { requests = requests.map((r) => (r.id === d[1] ? { ...r, status: d[2] === "approve" ? "approved" : "rejected" } : r)); return { status: d[2] === "approve" ? "approved" : "rejected", event_id: "ev-9" }; }
  return NONE_BLAST;
}
