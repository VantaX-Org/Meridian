/** Cutover simulation fixtures, shaped like api/routes/cutover.py. Seeding, editing and trying a change change the fixture. */
import type { Overrides, SimStep, Simulation, Step, StepBody, Timing } from "../cutover";

export const NONE_CUTOVER = Symbol("not a cutover path");

const ago = (d: number) => new Date(Date.now() - d * 86_400_000).toISOString();
const bad = (detail: string, extra: object = {}) => Object.assign(new Error(detail), { status: 422, response: { status: 422, data: { detail, ...extra } } });
const tm = (stage: Timing["stage"], seconds: number): Timing => ({ id: `tr-${stage}-${seconds}`, stage, started_at: ago(30), finished_at: ago(30), seconds, records: 31_500, ok: true, source: "auto", note: null });
const step = (n: number, o: Partial<Step>): Step => ({ id: `cs-${n}`, seq: n, name: `Step ${n}`, kind: "load", module: null, owner_label: null, depends_on: [], auto: true, fixed_minutes: null, scales_with: "records", in_window: true, timings: [], ...o });
const seed = (): Step[] => [
  step(1, { name: "Extract material master", kind: "extract", module: "material_master", timings: [tm("mock1", 1_800), tm("mock2", 1_700)] }),
  step(2, { name: "Load material master", kind: "load", module: "material_master", depends_on: ["cs-1"], owner_label: "Load lead", timings: [tm("mock1", 7_200), tm("mock2", 6_500)] }),
  step(3, { name: "Load business partner", kind: "load", module: "business_partner", depends_on: ["cs-1"], timings: [tm("mock1", 3_000)] }),
  step(4, { name: "Reconcile", kind: "reconcile", module: null, depends_on: ["cs-2", "cs-3"], timings: [tm("mock1", 900)] }),
  step(5, { name: "Business sign-off call", kind: "manual", auto: false, scales_with: "none", fixed_minutes: 30, depends_on: ["cs-4"], owner_label: "Programme lead" }),
];
let steps: Step[] = [];
let seeded = false;
export const resetCutoverFixture = () => { steps = []; seeded = false; };
resetCutoverFixture();

const sim = (o: Overrides = {}): Simulation => {
  const live = steps.filter((s) => !(o.exclude ?? []).includes(s.id));
  const dur = (s: Step): number | null => (o.durations?.[s.id] ?? (s.timings.length ? Math.round(s.timings.map((x) => x.seconds ?? 0).reduce((a, b) => a + b, 0) / s.timings.length) : s.fixed_minutes ? s.fixed_minutes * 60 : null));
  let at = 0;
  const out: SimStep[] = live.map((s) => {
    const p50 = dur(s);
    const start = at;
    at += p50 ?? 0;
    return { step_id: s.id, name: s.name, kind: s.kind, module: s.module, p50, low: p50 && Math.round(p50 * 0.9), high: p50 && Math.round(p50 * 1.2), basis: s.timings.length ? "measured" : p50 ? "planned" : "unknown", basis_stage: s.timings.length ? "mock2" : null, confidence: s.timings.length > 1 ? "medium" : s.timings.length ? "low" : "none", start_offset: p50 === null ? null : start, end_offset: p50 === null ? null : at, slack: 0, critical: true };
  });
  const missing = out.filter((s) => s.p50 === null).map((s) => ({ step_id: s.step_id, name: s.name }));
  const window = 14 * 3_600;
  const p50 = at;
  const verdict: Simulation["verdict"] = missing.length ? "incomplete" : p50 > window ? "over" : p50 * 1.2 > window ? "tight" : "fits";
  return { id: null, verdict, window_seconds: window, duration_p50: p50, duration_low: Math.round(p50 * 0.9), duration_high: Math.round(p50 * 1.2), gap_p50: p50 - window, gap_high: Math.round(p50 * 1.2) - window, basis_stage: "mock2",
    critical_path: out.map((s) => s.step_id), steps: out, preparation: [], biggest: [...out].filter((s) => s.p50).sort((a, b) => (b.p50 ?? 0) - (a.p50 ?? 0)).slice(0, 3).map((s) => ({ step_id: s.step_id, name: s.name, p50: s.p50 ?? 0, share: p50 ? (s.p50 ?? 0) / p50 : 0 })),
    missing, volume: { material_master: 31_500, business_partner: 16_710 }, created_at: ago(0) };
};

export function cutoverRead(path: string): unknown {
  const m = /^\/migration\/waves\/([^/]+)\/cutover\/(steps|simulation)$/.exec(path);
  if (!m) return NONE_CUTOVER;
  if (m[2] === "steps") return { items: steps, stages: seeded ? [{ stage: "mock1", actual_start: ago(30), actual_end: ago(19), steps_timed: 4 }, { stage: "mock2", actual_start: ago(8), actual_end: null, steps_timed: 2 }] : [] };
  if (!steps.length) throw Object.assign(new Error("not_found"), { status: 404, response: { status: 404, data: { detail: "not_found" } } });
  return sim();
}

export function cutoverWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  if (method === "POST" && /^\/migration\/waves\/[^/]+\/cutover\/seed$/.test(path)) { const added = steps.length ? 0 : 5; if (!steps.length) { steps = seed(); seeded = true; } return { added }; }
  if (method === "POST" && /\/cutover\/steps$/.test(path)) {
    const b = body as unknown as StepBody;
    if (steps.some((s) => s.name === b.name)) throw bad("A step with this name exists.");
    const n = steps.length + 1;
    const s = step(n, { ...b, id: `cs-${n}`, auto: false, timings: [] });
    const cyc = (b.depends_on ?? []).includes(s.id) ? [b.name, b.name] : null;
    if (cyc) throw bad("The steps depend on each other.", { cycle: cyc });
    steps = [...steps, s];
    return s;
  }
  const one = /^\/migration\/cutover\/steps\/([^/]+)$/.exec(path);
  if (one && method === "PATCH") {
    const s = steps.find((x) => x.id === one[1]);
    if (!s) throw bad("unknown step");
    const dep = (body.depends_on as string[] | undefined) ?? [];
    if (dep.includes(s.id)) throw bad("The steps depend on each other.", { cycle: [s.name, s.name] });
    Object.assign(s, body);
    return s;
  }
  if (one && method === "DELETE") {
    if (steps.some((x) => x.depends_on.includes(one[1]))) throw Object.assign(new Error("in use"), { status: 409, response: { status: 409, data: { detail: "Another step depends on this one." } } });
    steps = steps.filter((x) => x.id !== one[1]);
    return undefined;
  }
  const tim = /^\/migration\/cutover\/steps\/([^/]+)\/timings$/.exec(path);
  if (tim && method === "POST") {
    const s = steps.find((x) => x.id === tim[1]);
    if (!s) throw bad("unknown step");
    if (String(body.finished_at) < String(body.started_at)) throw bad("The finish is before the start.");
    const t: Timing = { id: `tr-m-${s.timings.length + 1}`, note: (body.note as string | null) ?? null, stage: body.stage as Timing["stage"], started_at: String(body.started_at), finished_at: String(body.finished_at), seconds: Math.round((Date.parse(String(body.finished_at)) - Date.parse(String(body.started_at))) / 1000), records: null, ok: body.ok !== false, source: "manual" };
    s.timings = [...s.timings, t];
    return t;
  }
  if (method === "POST" && /\/cutover\/capture$/.test(path)) return { job_id: "job-cut" };
  if (method === "POST" && /\/cutover\/simulate$/.test(path)) return sim((body.overrides ?? {}) as Overrides);
  return NONE_CUTOVER;
}

export function cutoverDownload(path: string): { name: string; text: string } | undefined {
  const m = /\/cutover\/runbook\.(xlsx|pdf)$/.exec(path);
  return m ? { name: `cutover_runbook.${m[1]}`, text: "Fixture runbook\n" } : undefined;
}
