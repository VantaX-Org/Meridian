/** Readiness forecast fixtures, shaped like api/routes/readiness_forecast.py. Dates are offsets from today so the demo stays current. */
import type { Forecast, InsightsWave, Readiness, ReadinessItem, ReadinessPoint, StagePlanRow } from "../readiness-forecast";

export const NONE_READINESS = Symbol("not a readiness forecast path");

const day = (d: number) => new Date(Date.now() + d * 86_400_000).toISOString().slice(0, 10);
/** The fixture answers for every fixture wave (w-1 to w-3, wave-1); the numbers are those of the master-data wave. */
const WAVE = "w-2";
const isWave = (id: string) => /^(w-\d+|wave-1)$/.test(id);
const rates = (remaining: number, closed: number, arrived: number) => ({ remaining, closed_per_week: closed, arrived_per_week: arrived, net_per_week: closed - arrived, weeks: 4 });
const fc = (status: Forecast["status"], over: Partial<Forecast> = {}): Forecast => ({
  status, exit_p50: day(40), exit_early: day(28), exit_late: day(60), deadline: day(35), deadline_stage: "mock2", required_per_week: 96, confidence: "medium",
  by_class: { rule: rates(412, 38, 51), decision: rates(120, 30, 10), load: rates(60, 12, 2) },
  reasons: ["412 records with an open rule result; 38 closed and 51 arrived per week over 4 weeks.", "The work arriving is larger than the work closed."], ...over,
});
const items = (dim: string): ReadinessItem[] => dim === "org_unit"
  ? [{ ref: "company_code:1000", label: "Company code 1000", module: "material_master", records: 9_000, ready: 8_000, score: 88.89, open_rule: 700, open_decision: 200, open_load: 100, forecast: null },
     { ref: "plant:2100", label: "Plant 2100", module: "material_master", records: 4_000, ready: 3_000, score: 75, open_rule: 800, open_decision: 100, open_load: 100, forecast: null }]
  : dim === "process"
  ? [{ ref: "order_to_cash", label: "Order to cash", module: null, records: 20_000, ready: 17_500, score: 87.5, open_rule: 1_500, open_decision: 600, open_load: 400, forecast: null }]
  : [
    { ref: "material_master", label: "Material master", module: "material_master", records: 31_500, ready: 29_000, score: 92.06, open_rule: 412, open_decision: 120, open_load: 60, forecast: fc("will_miss") },
    { ref: "business_partner", label: "Business partner", module: "business_partner", records: 16_710, ready: 16_000, score: 95.75, open_rule: 200, open_decision: 40, open_load: 20, forecast: fc("on_track", { exit_p50: day(20), exit_late: day(30), by_class: { rule: rates(200, 60, 5), decision: rates(40, 12, 2), load: rates(20, 8, 0) }, reasons: ["200 records with an open rule result; 60 closed and 5 arrived per week over 4 weeks."] }) },
    { ref: "gl_account", label: "G/L account", module: "gl_account", records: 3_000, ready: 2_900, score: 96.67, open_rule: 80, open_decision: 20, open_load: 0, forecast: fc("not_converging", { exit_p50: null, exit_early: null, exit_late: null, reasons: ["More work is arriving than is being closed."] }) },
    { ref: "customer", label: "Customer", module: "customer", records: 8_000, ready: 7_000, score: 87.5, open_rule: 700, open_decision: 200, open_load: 100, forecast: fc("no_history", { exit_p50: null, exit_early: null, exit_late: null, confidence: null, reasons: ["No decision has closed a record in the last 4 weeks."] }) },
  ];
const readiness = (dim: string, id = WAVE): Readiness => {
  const rows = items(dim);
  const sum = (k: "records" | "ready" | "open_rule" | "open_decision" | "open_load") => rows.reduce((a, r) => a + r[k], 0);
  return { taken_on: day(0), wave: { id, name: "Wave 2: master data", stage: "mock1", min_readiness: 95 }, deadline: { stage: "mock2", date: day(35) }, items: rows,
    total: { records: sum("records"), ready: sum("ready"), score: Math.round((sum("ready") / sum("records")) * 10_000) / 100, open_rule: sum("open_rule"), open_decision: sum("open_decision"), open_load: sum("open_load") } };
};
const history = (): ReadinessPoint[] => Array.from({ length: 8 }, (_, i) => ({ taken_on: day(-49 + i * 7), score: 80 + i * 1.6, open_rule: 900 - i * 60, open_decision: 300 - i * 20, open_load: 100 - i * 6, exit_p50: day(30 + i * 2) }));
const seedPlan = (): StagePlanRow[] => [
  { stage: "mock1", planned_start: `${day(-30)}T08:00:00Z`, planned_end: `${day(-20)}T18:00:00Z`, posting_date: day(-30), parallel_loads: 2, note: null, actual_start: `${day(-30)}T09:10:00Z`, actual_end: `${day(-19)}T12:00:00Z` },
  { stage: "mock2", planned_start: `${day(35)}T08:00:00Z`, planned_end: `${day(40)}T18:00:00Z`, posting_date: day(35), parallel_loads: 3, note: "Second mock", actual_start: null, actual_end: null },
  { stage: "dress", planned_start: null, planned_end: null, posting_date: null, parallel_loads: 0, note: null, actual_start: null, actual_end: null },
  { stage: "cutover", planned_start: `${day(90)}T18:00:00Z`, planned_end: `${day(92)}T06:00:00Z`, posting_date: day(92), parallel_loads: 3, note: null, actual_start: null, actual_end: null },
];
let plan = seedPlan();
export const resetReadinessFixture = () => { plan = seedPlan(); };
const bad = (detail: string) => Object.assign(new Error(detail), { status: 422, response: { status: 422, data: { detail } } });

const insights = (): InsightsWave[] => [
  { wave_id: WAVE, name: "Wave 2: master data", stage: "mock1", deadline: { stage: "mock2", date: day(35) }, status: "will_miss", exit_p50: day(40), missing: [
    { module: "material_master", label: "Material master", status: "will_miss", exit_p50: day(40) }, { module: "gl_account", label: "G/L account", status: "not_converging", exit_p50: null }] },
];

export function readinessRead(path: string, params: Record<string, unknown> = {}): unknown {
  if (path === "/insights/readiness-forecast") return { waves: insights() };
  const m = /^\/migration\/waves\/([^/]+)\/(readiness|readiness\/history|stage-plan)$/.exec(path);
  if (!m) return NONE_READINESS;
  if (!isWave(decodeURIComponent(m[1]))) throw Object.assign(new Error("not_found"), { status: 404, response: { status: 404, data: { detail: "not_found" } } });
  if (m[2] === "readiness") return readiness(String(params.dimension ?? "object"), decodeURIComponent(m[1]));
  if (m[2] === "readiness/history") return { items: history() };
  return { items: plan };
}

export function readinessWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  if (method === "POST" && /\/readiness\/refresh$/.test(path)) return { job_id: "job-rd" };
  const m = /^\/migration\/waves\/[^/]+\/stage-plan\/([^/]+)$/.exec(path);
  if (method === "PUT" && m) {
    if (body.planned_start && body.planned_end && String(body.planned_end) <= String(body.planned_start)) throw bad("The end must be after the start.");
    const row = plan.find((r) => r.stage === m[1]);
    if (!row) throw bad("unknown stage");
    Object.assign(row, body);
    return row;
  }
  return NONE_READINESS;
}
