/** Process evidence fixtures, shaped like api/routes/process_evidence.py. Starting a read moves the run through building to done. */
import type { EvidenceRun, TableCoverage } from "../process-evidence";

export const NONE_EVIDENCE = Symbol("not a process evidence path");

const FROM = "2024-12-18";
const cov = (status: TableCoverage["status"], rows: number | null, o: Partial<TableCoverage> = {}): TableCoverage => ({ status, rows, reason: null, from: FROM, ...o });
const coverage = (): Record<string, TableCoverage> => ({
  CDHDR: cov("ok", 2_100_000, { from: "2025-12-18" }), CDPOS: cov("partial", 20_000_000, { from: "2025-12-18", reason: "Stopped at the row limit." }),
  EKKO: cov("ok", 410_000), EKPO: cov("ok", 980_000), EKBE: cov("ok", 1_200_000), EBAN: cov("ok", 66_000),
  VBAK: cov("ok", 240_000), VBAP: cov("ok", 700_000), LIKP: cov("ok", 180_000), LIPS: cov("ok", 410_000), VBRK: cov("ok", 150_000), VBRP: cov("ok", 380_000),
  BSIK: cov("ok", 30_000, { from: null }), BSID: cov("not_read", null, { from: null, reason: "The system refused the read." }), RBKP: cov("ok", 52_000),
  AUFK: cov("ok", 22_000), AFKO: cov("ok", 22_000), MARD: cov("ok", 310_000, { from: null }), MBEW: cov("not_licensed", null, { from: null }),
});
const run = (status: EvidenceRun["status"], o: Partial<EvidenceRun> = {}): EvidenceRun => ({
  id: "ev-1", system_id: "sys-ecc", version_id: "ver-ev-1", status, changedoc_from: "2025-12-18", doc_from: FROM, evidence_date: "2026-12-21", values_mode: "masked",
  coverage: coverage(), stages: { field_actions: { status: "ok", rows: 41_000, seconds: 80 }, field_usage: { status: "ok", rows: 9_000, seconds: 30 }, open_documents: { status: "ok", rows: 120_000, seconds: 140 }, fix_after_create: { status: "ok", rows: 320, seconds: 40 }, dormant: { status: "ok", rows: 5_400, seconds: 25 }, value_behaviour: { status: "ok", rows: 600, seconds: 12 } },
  manifest_sha256: "ab12cd34", error: null, requested_by_label: "Aisha Dlamini", created_at: "2026-12-21T01:00:00Z", finished_at: status === "done" || status === "partial" ? "2026-12-21T01:40:00Z" : null, ...o,
});

let started = 0;
let none = false;
export const resetEvidenceFixture = () => { started = 0; none = false; };
/** Test hook: serve a system that was never read. */
export const setEvidenceNone = (on: boolean) => { none = on; };

export function evidenceRead(path: string): unknown {
  if (/^\/systems\/[^/]+\/process-evidence\/current$/.test(path)) {
    if (none && !started) return { run: null, stale: false, age_days: null };
    if (started === 1) { started = 2; return { run: run("building", { evidence_date: null }), stale: false, age_days: 0 }; }
    return { run: run("partial"), stale: false, age_days: 2 };
  }
  if (/^\/systems\/[^/]+\/process-evidence\/runs$/.test(path)) return { items: none ? [] : [run("partial")] };
  if (/^\/process-evidence\/runs\/[^/]+$/.test(path)) return run("partial");
  if (/^\/process-evidence\/runs\/[^/]+\/flow$/.test(path)) return { items: [{ from: { table: "EKKO", key: "4500000001" }, to: { table: "MKPF", key: "5000000001" }, type: "goods_receipt", date: "2026-11-02" }, { from: { table: "MKPF", key: "5000000001" }, to: { table: "RBKP", key: "5100000001" }, type: "invoice_receipt", date: "2026-11-09" }] };
  return NONE_EVIDENCE;
}
export function evidenceWrite(method: string, path: string): unknown {
  if (method === "POST" && /^\/systems\/[^/]+\/process-evidence\/runs$/.test(path)) { started = 1; return { run_id: "ev-2", job_id: "job-ev-2" }; }
  return NONE_EVIDENCE;
}
