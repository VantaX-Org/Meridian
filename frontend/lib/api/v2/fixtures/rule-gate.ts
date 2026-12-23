/** Sample review and intent check fixtures, shaped like api/routes/rule_gate.py and rule_authoring.py (Wave 5 spec 9.1, 9.2). Answers and approvals change the fixture. */
import { toppedUp, type Answer, type Expected, type GateReview, type GateReviewDetail, type GateSample, type IntentDetail, type RuleTest, type ThresholdsResponse, type Thresholds, type Verdict } from "../rule-gate";

export const NONE_RULE_GATE = Symbol("not a rule gate path");
const ago = (d: number) => new Date(Date.now() - d * 86_400_000).toISOString();
const nf = () => Object.assign(new Error("not_found"), { status: 404, response: { status: 404, data: { detail: "not_found" } } });
const conflict = (detail: string) => Object.assign(new Error(detail), { status: 409, response: { status: 409, data: { detail } } });
const unprocessable = (detail: string) => Object.assign(new Error(detail), { status: 422, response: { status: 422, data: { detail } } });
const DEFAULTS: Thresholds = { sample: 30, min_low: 0.8, min_precision: 0.9, min_evidence: 10, provisional_days: 90 };
const KEYS = ["000000000000000211", "000000000000000232", "000000000000000342", "000000000000000100", "000000000000000117", "000000000000000125", "000000000000000131", "000000000000000203", "000000000000000342", "000000000000004410", "000000000000004411", "000000000000004412"];
const sample = (n: number, i: number): GateSample => ({
  id: `gs-${n}-${i}`, ordinal: i + 1, grain: "MATNR", record_key: `MATNR=${KEYS[i % KEYS.length]}`, field_values: { "MARA.MTART": i % 3 === 0 ? "HAWA" : "FERT", "MARA.MATKL": i % 4 === 0 ? "" : "001" }, origin: "random", verdict: null, note: null, verdict_by_label: null,
});
const base = (n: number, o: Partial<GateReview>): GateReview => ({
  id: `gr-${n}`, source: "learned", source_ref: `lp-00${n}`, module: "material_master", rule_id: null, rule_message: null, status: "open", population: 61_816, hits: 212, sample_size: 12, census: false,
  strata: { field: "BUKRS", groups_total: 14, groups_in_sample: 6 }, correct: 0, wrong: 0, unsure: 0, open: 12, precision: null, precision_low: null, thresholds: DEFAULTS, reason: null, version_id: "v-fixture-2",
  created_by_label: "Demo author", closed_by_label: null, created_at: ago(1), closed_at: null, ...o,
});
let reviews: GateReview[] = [];
let samples: Record<string, GateSample[]> = {};
const seed = () => {
  reviews = [
    base(1, { source_ref: "lp-001", rule_message: "Plant MRP type follows material type", sample_size: 12, open: 12 }),
    base(2, { source: "promotion", source_ref: "material_master:MM_GEN_MARA_BRGEW_NULL", status: "passed", rule_id: "MM_GEN_MARA_BRGEW_NULL", rule_message: "Gross weight is set", sample_size: 30, open: 0, correct: 29, wrong: 1, precision: 0.9667, precision_low: 0.833, closed_by_label: "Demo steward", closed_at: ago(2) }),
    base(3, { source: "authored", source_ref: "dr-001", status: "provisional", rule_message: "Net weight above gross weight", hits: 3, population: 61_816, census: true, sample_size: 3, open: 0, correct: 3, wrong: 0, precision: 1, precision_low: 0.439, reason: "Too few failing records to estimate precision", closed_by_label: "Demo steward", closed_at: ago(1) }),
    base(4, { source_ref: "lp-002", status: "failed", rule_message: "Division comes from a fixed list", sample_size: 12, open: 0, correct: 8, wrong: 4, precision: 0.6667, precision_low: 0.39, reason: "4 of 12 should not be flagged", closed_by_label: "Demo steward", closed_at: ago(3) }),
  ];
  samples = Object.fromEntries(reviews.map((r) => [r.id, Array.from({ length: r.sample_size }, (_, i) => sample(Number(r.id.slice(3)), i))]));
  // the closed reviews carry their verdicts
  for (const r of reviews.filter((x) => x.open === 0)) samples[r.id] = samples[r.id].map((s, i) => ({ ...s, verdict: (i < r.wrong ? "wrong" : "correct") as Verdict, verdict_by_label: "Demo steward" }));
};
const sheet = (r: GateReview): GateReview => ({ ...r, open: samples[r.id].filter((s) => !s.verdict).length });
export const resetRuleGateFixture = () => { seed(); intents = {}; thresholds = { ...DEFAULTS }; };
let thresholds: Thresholds = { ...DEFAULTS };
const thresholdsOut = (): ThresholdsResponse => ({ ...thresholds, defaults: DEFAULTS, mode: "enforce" });
let intents: Record<string, IntentDetail> = {};

const wilson = (k: number, n: number) => { const z = 1.959964; const p = k / n; return (p + (z * z) / (2 * n) - z * Math.sqrt((p * (1 - p)) / n + (z * z) / (4 * n * n))) / (1 + (z * z) / n); };
function close(r: GateReview): GateReview {
  const rows = samples[r.id];
  const c = rows.filter((s) => s.verdict === "correct").length, w = rows.filter((s) => s.verdict === "wrong").length, u = rows.filter((s) => s.verdict === "unsure").length;
  const open = rows.filter((s) => !s.verdict).length;
  if (open) throw conflict(`${open} records are still open.`);
  if (u > rows.length * 0.2) throw conflict("Too many records are marked cannot tell.");
  const j = c + w, p = j ? c / j : null, low = j ? wilson(c, j) : null;
  let status: GateReview["status"]; let reason: string | null = null;
  if (j < thresholds.min_evidence) { status = w ? "failed" : "provisional"; reason = w ? "Too few records and at least one wrong" : "Too few failing records to estimate precision"; }
  else { status = (r.census ? (p ?? 0) >= thresholds.min_precision : (low ?? 0) >= thresholds.min_low) ? "passed" : "failed"; reason = status === "failed" ? `${w} of ${j} should not be flagged` : null; }
  return { ...r, status, correct: c, wrong: w, unsure: u, open: 0, precision: p, precision_low: low, reason, closed_by_label: "Demo steward", closed_at: new Date().toISOString() };
}

const tst = (n: number, kind: RuleTest["kind"], actual: Expected, note: string | null = null): RuleTest => ({ id: `rt-${n}`, kind, grain: "MATNR", record_key: `MATNR=${KEYS[n % KEYS.length]}`, field_values: { "MARA.MATKL": kind === "real_fail" || kind === "derived_fail" ? "" : "001", "MARA.MTART": kind === "out_of_scope" ? "DIEN" : "FERT" }, change_note: note, actual, expected: null, answered_by_label: null });
const intent = (id: string, draft: string, complete = true): IntentDetail => ({
  id, draft_id: draft, module: "material_master", description: "Flag finished goods that have no material group.",
  paraphrase: "Flags a material when Material Group (MARA.MATKL) is empty. Only for materials whose Material type (MARA.MTART) is FERT or HALB. Materials flagged for deletion are not judged.",
  paraphrase_complete: complete, status: "open", version_id: "v-fixture-2", gate_review_id: null, created_by_label: "Demo author", approved_by_label: null,
  rule_text: "id: ZR000500\ncheck_class: null_check\nfield: MARA.MATKL\napplies_when:\n  MARA.MTART: [FERT, HALB]",
  tests: [tst(1, "real_fail", "fail"), tst(2, "real_fail", "fail"), tst(3, "real_pass", "pass"), tst(4, "real_pass", "pass"), tst(5, "out_of_scope", "out_of_scope"), tst(6, "derived_fail", "fail", "Material Group emptied for this test")],
});

export function ruleGateRead(path: string, params: Record<string, unknown> = {}): unknown {
  if (path === "/rule-gate/reviews") {
    const items = reviews.map(sheet).filter((r) => (!params.status || r.status === params.status) && (!params.module || r.module === params.module) && (!params.source || r.source === params.source));
    return { items, next: null, open: items.filter((r) => r.status === "open" || r.status === "sampling").length };
  }
  const one = /^\/rule-gate\/reviews\/([^/]+)$/.exec(path);
  if (one) { const r = reviews.find((x) => x.id === one[1]); if (!r) throw nf(); return { ...sheet(r), samples: samples[r.id] } satisfies GateReviewDetail; }
  if (path === "/rule-gate/thresholds") return thresholdsOut();
  const it = /^\/rule-authoring\/intent\/([^/]+)$/.exec(path);
  if (it) { const x = intents[it[1]]; if (!x) throw nf(); return x; }
  const rt = /^\/rules\/([^/]+)\/tests$/.exec(path);
  if (rt) return rt[1] === "ZR000412" ? { items: intent("x", "dr-001").tests.map((t) => ({ ...t, expected: t.actual })), last_replay: { ok: true, at: ago(0), tests: 6, changed: 0, stale: 0 } } : { items: [], last_replay: null };
  return NONE_RULE_GATE;
}

export function ruleGateWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  if (method === "POST" && path === "/rule-gate/reviews") {
    const found = reviews.find((r) => r.source === body.source && r.source_ref === body.source_ref);
    if (found) return sheet(found);
    const n = reviews.length + 1;
    const r = base(n, { source: body.source as GateReview["source"], source_ref: String(body.source_ref), sample_size: 6, open: 6 });
    reviews = [...reviews, r];
    samples[r.id] = Array.from({ length: 6 }, (_, i) => sample(n, i));
    return r;
  }
  const a = /^\/rule-gate\/reviews\/([^/]+)\/(answers|top-up|close|switch-off)$/.exec(path);
  if (method === "POST" && a) {
    const r = reviews.find((x) => x.id === a[1]);
    if (!r) throw nf();
    if (a[2] === "answers") {
      const list = (body.answers ?? []) as Answer[];
      samples[r.id] = samples[r.id].map((s) => { const x = list.find((y) => y.sample_id === s.id); return x ? { ...s, verdict: x.verdict, note: x.note ?? null, verdict_by_label: "Demo steward" } : s; });
      const open = samples[r.id].filter((s) => !s.verdict).length;
      return { answered: list.length, open };
    }
    if (a[2] === "top-up") {
      if (toppedUp({ samples: samples[r.id] })) throw conflict("This review was already topped up.");
      const n = samples[r.id].length;
      samples[r.id] = [...samples[r.id], ...Array.from({ length: 6 }, (_, i) => ({ ...sample(Number(r.id.slice(3)), n + i), id: `gs-${r.id}-t${i}`, origin: "top_up" }))];
      const next = { ...r, status: "open" as const, sample_size: n + 6, reason: null, closed_at: null, closed_by_label: null };
      reviews = reviews.map((x) => (x.id === r.id ? next : x));
      return sheet(next);
    }
    if (a[2] === "switch-off") throw conflict("only the failed review of a rule that was live before the gate can switch it off");
    const next = close(sheet(r));
    reviews = reviews.map((x) => (x.id === r.id ? next : x));
    return next;
  }
  if (method === "PUT" && path === "/rule-gate/thresholds") { thresholds = { ...thresholds, ...(body as Partial<Thresholds>) }; return thresholdsOut(); }
  const d = /^\/rule-authoring\/drafts\/([^/]+)\/intent$/.exec(path);
  if (method === "POST" && d) { const id = `ic-${Object.keys(intents).length + 1}`; intents[id] = { ...intent(id, d[1]), description: String(body.description ?? "") }; return intents[id]; }
  const ia = /^\/rule-authoring\/intent\/([^/]+)\/(answers|approve)$/.exec(path);
  if (method === "POST" && ia) {
    const x = intents[ia[1]];
    if (!x) throw nf();
    if (ia[2] === "answers") {
      const list = (body.answers ?? []) as { test_id: string; expected: Expected }[];
      const tests = x.tests.map((t) => { const y = list.find((z) => z.test_id === t.id); return y ? { ...t, expected: y.expected, answered_by_label: "Demo steward" } : t; });
      const mismatches = tests.filter((t) => t.expected && t.expected !== t.actual).map((t) => t.id);
      intents[x.id] = { ...x, tests, status: mismatches.length ? "mismatch" : "open" };
      return { answered: list.length, open: tests.filter((t) => !t.expected).length, mismatches };
    }
    if (x.tests.some((t) => !t.expected) || x.status === "mismatch") throw conflict("Every test needs an answer and none may differ.");
    if (!x.paraphrase_complete && !body.read_rule_text) throw unprocessable("part of this rule has no plain reading: confirm that you read the rule text");
    const review = base(reviews.length + 1, { source: "authored", source_ref: x.draft_id, sample_size: 6, open: 6 });
    reviews = [...reviews, review]; samples[review.id] = Array.from({ length: 6 }, (_, i) => sample(reviews.length, i));
    intents[x.id] = { ...x, status: "approved", approved_by_label: "Demo steward", gate_review_id: review.id };
    return { intent: intents[x.id], review };
  }
  return NONE_RULE_GATE;
}
resetRuleGateFixture();
