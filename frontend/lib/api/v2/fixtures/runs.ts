/**
 * Fixture answers for step 3: the run timeline, compare, versions, jobs and the system reads. Built from the same
 * prototype numbers as the landscape fixture: eight weekly runs of ECC production, the 2 Oct run pinned as baseline,
 * the 16 Oct run current. Between those two the per-object scores are the prototype's, so the compare totals reconcile
 * with its rows (14 newly failing, 37 fixed, 23 worse, 61 better); the other runs interpolate. Counts and lists come
 * from one generator, so GET /runs/{a}/vs/{b}/summary and GET /versions/compare always agree, as the backend's do.
 *
 * `?job=running` adds one running extraction, for the job line.
 */
import landscapeJson from "./landscape.json";
import runsJson from "./runs.json";
import sfLandscapeJson from "./sf-landscape.json";
import { fixtureParam } from "../fixture";
import { LIBRARY, type LibraryRule } from "./library";
import { formatDate } from "@/lib/format";
import { fixtureMultiCompare, fixtureSfHead as sfHead } from "@/lib/api/next/runs-fixture";
import type { Landscape, LandscapeCell } from "../types";
import type { ChangeKind, CheckChange, CompareObject, CompareSide, CompareSummary, ScoreContribution, ScoreDelta, TimelineRun, VersionCompare, VersionHead } from "../runs";
import type { Job, JobStage, JobTable } from "@/types/jobs";
import type { SAPSystemExtended, SyncProfile } from "@/types/api";
import type { SystemObject, SystemVersion } from "@/lib/api/system-objects";
import type { ConfigLoad } from "@/lib/api/config-load";

const L = landscapeJson as unknown as Landscape;
const RUNS = (runsJson as unknown as { versions: { id: string; run_at: string; run_number: number }[] }).versions; // newest first
const ECC = L.systems[0];
const S4 = L.systems[1];
const SF = L.systems[2];
/** An S/4HANA Cloud target that is not in the landscape (no extract): the target of migration run mig-0004. */
export const S4C_ID = "a1b2c3d4-0004-4000-8000-000000000004";
/** A SAP Concur target, not in the landscape either: the target of migration run mig-0005. */
export const CNQ_ID = "a1b2c3d4-0005-4000-8000-000000000005";
/** The SuccessFactors run (sf-landscape.json): one analysed run over its nine objects. */
const SF_RUN = sfLandscapeJson as unknown as { run_id: string; run_at: string; cells: LandscapeCell[] };

export const NONE = Symbol("no-runs-fixture");
type Params = Record<string, string | number | boolean | undefined>;

class FixtureNotFound extends Error {
  status = 404;
  constructor(path: string) {
    super(`No fixture for ${path}`);
  }
}

// ── State a fixture session can change: the pinned baseline and which runs are archived ──────────

const BASELINE_DEFAULT = RUNS[2].id; // 2 Oct
const state: { baseline: string | null; archived: Set<string>; retried: Set<string>; tested: Record<string, boolean>; started: Job[]; labels: Record<string, string> } = { baseline: BASELINE_DEFAULT, archived: new Set(), retried: new Set(), tested: {}, started: [], labels: {} };

/** Puts the fixture session back as it started: tests call this between cases. */
/** Jobs a fixture session cancelled. */
const cancelled = new Set<string>();

export function resetRunsFixture(): void {
  state.baseline = BASELINE_DEFAULT;
  state.archived = new Set();
  state.retried = new Set();
  state.tested = {};
  state.started = [];
  cancelled.clear();
}

// ── Per-object history ───────────────────────────────────────────────────────────────────────

/** [measured on 2 Oct, measured on 16 Oct, newly failing, fixed, worse, better] from the prototype's compare. */
const CMP: Record<string, [number, number, number, number, number, number]> = {
  material_master: [69.8, 71.8, 3, 9, 3, 20],
  business_partner: [77.6, 78.4, 1, 3, 1, 5],
  accounts_payable: [77.3, 76.9, 3, 1, 5, 2],
  accounts_receivable: [72.8, 74.2, 1, 4, 2, 6],
  fi_gl: [92.9, 93.4, 0, 2, 0, 3],
  asset_accounting: [73.4, 72.6, 2, 1, 4, 1],
  controlling: [77.9, 79.1, 1, 3, 1, 4],
  mm_purchasing: [74.4, 75.3, 0, 3, 1, 4],
  sd_sales_orders: [79.2, 81.0, 1, 5, 2, 8],
  plant_maintenance: [74.1, 73.5, 2, 0, 3, 1],
  production_planning: [76.2, 77.7, 0, 2, 1, 3],
  project_system: [87.5, 88.6, 0, 1, 0, 1],
  quality_management: [90.4, 91.2, 0, 1, 0, 1],
  hcm: [79.8, 80.4, 0, 1, 0, 1],
  sd_customer_master: [77.5, 78.2, 0, 1, 0, 1],
};
const MODULES = L.objects.map((o) => o.module);
const r1 = (n: number) => Math.round(n * 10) / 10;

/** Index in RUNS (0 newest) to the run number 1 to 8, oldest first. */
const numberOf = (id: string): number => {
  const i = RUNS.findIndex((r) => r.id === id);
  return i < 0 ? 8 : RUNS.length - i;
};

function cellOf(module: string): LandscapeCell {
  return L.cells.find((c) => c.module === module) as LandscapeCell;
}

function measuredAt(module: string, k: number): number {
  const [before, after] = CMP[module];
  const idx = MODULES.indexOf(module);
  if (k >= 6) return r1(before + ((after - before) * (k - 6)) / 2);
  const wobble = (((k * 7 + idx) % 3) - 1) * 0.2;
  return r1(before - (6 - k) * 0.4 + wobble);
}

function shownAt(module: string, k: number): { score: number; capped: boolean } {
  const raw = measuredAt(module, k);
  const cell = cellOf(module);
  const cap = cell.capped ? (cell.cap_level ?? 70) : null;
  return cap !== null && raw > cap ? { score: cap, capped: true } : { score: raw, capped: false };
}

function recordsAt(module: string, k: number): number {
  const idx = MODULES.indexOf(module);
  const base = cellOf(module).records_checked ?? 0;
  return Math.round(base * (1 - (0.004 * (1 + (idx % 3)) * (8 - k)) / 2));
}

/** Rules added since each run: 11 at the baseline, 5 at the run before the latest, none in the latest. */
function rulesAt(module: string, k: number): number {
  const idx = MODULES.indexOf(module);
  const added = k >= 8 ? 0 : k === 7 ? 5 : 11;
  return (cellOf(module).rules_measured ?? 0) - (idx < added ? 1 : 0);
}

const KINDS = ["scheduled", "scheduled", "manual", "scheduled", "scheduled", "scheduled", "scheduled", "scheduled"];
const DURATIONS = [655, 690, 701, 668, 712, 694, 688, 702];

function timelineRun(k: number): TimelineRun {
  const run = RUNS[RUNS.length - k];
  const objects: TimelineRun["objects"] = {};
  let records = 0;
  for (const m of MODULES) {
    const s = shownAt(m, k);
    const open = Math.round((recordsAt(m, k) * (100 - measuredAt(m, k))) / 1000);
    objects[m] = { score: s.score, raw_score: measuredAt(m, k), capped: s.capped, findings_open: open, findings_new: null, findings_closed: null, value_at_risk: { amount: open * 3.5, currency: "ZAR" } };
    records += recordsAt(m, k);
  }
  const pk = visibleRuns().filter((j) => j < k).pop();
  const prev = pk ? RUNS[RUNS.length - pk] : null;
  return { id: run.id, run_number: run.run_number, status: "complete", run_at: run.run_at, label: null, system_id: ECC.id, baseline: state.baseline === run.id, kind: KINDS[k - 1], objects, records_checked: records, duration_s: DURATIONS[k - 1], prev_id: prev?.id ?? null, prev_run_at: prev?.run_at ?? null, prev_run_number: prev?.run_number ?? null };
}

const visibleRuns = (): number[] => [1, 2, 3, 4, 5, 6, 7, 8].filter((k) => !state.archived.has(RUNS[RUNS.length - k].id));

export function fixtureTimeline(systemId: string | undefined, limit: number, module?: string, versionId?: string): { system_id: string | null; limit: number; runs: TimelineRun[] } {
  if (systemId && systemId !== ECC.id) return { system_id: systemId, limit, runs: [] };
  const ks = visibleRuns().filter((k) => !versionId || RUNS[RUNS.length - k].id === versionId).slice(-limit);
  const runs = ks.map(timelineRun).filter((r) => !module || module in r.objects);
  return { system_id: systemId ?? null, limit, runs };
}

/** Each rule's failing count across the visible runs: a steady fall that ends at the library's newest figure. */
function fixtureRuleTrend(systemId: string, limit: number) {
  if (systemId === "a1b2c3d4-0001-4000-8000-000000000001") systemId = ECC.id; // the generated runs' system
  if (systemId !== ECC.id) return { system_id: systemId, runs: [], rules: [] };
  const runs = visibleRuns().slice(-limit).map(timelineRun);
  const rules = LIBRARY.map((r) => ({
    module: r.module,
    check_id: r.check_id,
    failing: runs.map((_, i) => Math.round(r.failing * (1 + ((runs.length - 1 - i) * (r.check_id.length % 3)) / 20))),
  }));
  return { system_id: systemId, runs: runs.map(({ id, run_at, run_number }) => ({ id, run_at, run_number })), rules };
}

function head(k: number): VersionHead {
  const run = RUNS[RUNS.length - k];
  const summary: NonNullable<VersionHead["dqs_summary"]> = {};
  for (const m of MODULES) {
    const s = shownAt(m, k);
    const by_country = ["ZAF", "NAM", "BWA", "MOZ"].map((c, i) => {
      const records = 4200 - i * 900, sc = s.score === null ? null : Math.max(0, Math.min(100, s.score + 3 - i * 4));
      return { country: c, records, failing_records: sc === null ? 0 : Math.round(records * (100 - sc) / 100), score: sc };
    });
    summary[m] = { total_checks: rulesAt(m, k), composite_score: s.score, raw_score: measuredAt(m, k), capped: s.capped, by_country };
  }
  return {
    id: run.id,
    run_at: run.run_at,
    label: state.labels[run.id] ?? null,
    run_number: k,
    parent_version_id: k > 1 ? RUNS[RUNS.length - k + 1].id : null,
    status: "complete",
    dqs_summary: summary,
    metadata: { system_id: ECC.id, trigger: KINDS[k - 1], baseline: state.baseline === run.id, archived: state.archived.has(run.id), modules: MODULES },
    severity_counts: { critical: 70 - (8 - k) * 2, high: 412 - (8 - k) * 9, medium: 1210, low: 904 },
  };
}

function failedHead(): VersionHead {
  return {
    id: FAILED_RUN,
    run_at: "2026-07-27T05:10:00Z",
    label: null,
    run_number: null,
    parent_version_id: null,
    status: "failed",
    dqs_summary: null,
    metadata: { system_id: S4.id, trigger: "manual", baseline: false, archived: state.archived.has(FAILED_RUN) },
    severity_counts: null,
  };
}
const FAILED_RUN = "f0000000-0000-4000-8000-0000000000f1";
/** The ids of the generated runs (runs-fixture) answer with the nearest of the eight runs here. */
const canon = (id: string): string => {
  const m = /^f0000000-0000-4000-8000-(\d{12})$/.exec(id);
  return !m || id === FAILED_RUN ? id : RUNS[Number(m[1]) % RUNS.length].id;
};

function versionsPage(params: Params) {
  const includeArchived = params.include_archived === true || params.include_archived === "true";
  const ks = [8, 7, 6, 5, 4, 3, 2, 1].filter((k) => includeArchived || !state.archived.has(RUNS[RUNS.length - k].id));
  let rows = ks.map(head);
  const failedShown = includeArchived || !state.archived.has(FAILED_RUN);
  if (params.status === "failed") rows = failedShown ? [failedHead()] : [];
  else if (failedShown && (!params.system_id || params.system_id === S4.id)) rows = [...rows, failedHead()].sort((a, b) => b.run_at.localeCompare(a.run_at));
  if (params.system_id === SF.id) rows = params.status === "failed" ? [] : [sfHead()];
  else if (params.system_id && params.system_id !== ECC.id && params.system_id !== S4.id) rows = [];
  else if (params.system_id === ECC.id) rows = rows.filter((r) => r.metadata?.system_id === ECC.id);
  else if (params.system_id === S4.id) rows = rows.filter((r) => r.metadata?.system_id === S4.id);
  const group: Record<string, string[]> = { complete: ["complete", "agents_complete", "ai_enriched"], active: ["pending", "running"] };
  const keep = group[String(params.status)];
  if (keep) rows = rows.filter((r) => keep.includes(r.status));
  const limit = Number(params.limit ?? 20);
  const offset = Number(params.offset ?? 0);
  return { versions: rows.slice(offset, offset + limit), total: rows.length };
}

// ── Compare ──────────────────────────────────────────────────────────────────────────────────

function side(module: string, k: number): CompareSide {
  const s = shownAt(module, k);
  return { score: s.score, raw_score: measuredAt(module, k), capped: s.capped, records_checked: recordsAt(module, k), coverage: cellOf(module).coverage };
}

function countsFor(module: string, ka: number, kb: number): Record<ChangeKind, number> {
  const [, , nf, fx, w, b] = CMP[module];
  if (ka === kb) return { newly_failing: 0, fixed: 0, worse: 0, better: 0 };
  const sc = ka === 6 && kb === 8 ? 1 : Math.abs(kb - ka) / 2;
  const f = (n: number) => (ka === 6 && kb === 8 ? n : Math.round(n * sc));
  const want = { newly_failing: f(nf), fixed: f(fx), worse: f(w), better: f(b) };
  // A rule changes one way between two runs: never more changes than the object has rules to change.
  const room = (RULES_OF[module] ?? []).filter((r) => r.severity !== "critical").length;
  const sum = want.newly_failing + want.fixed + want.worse + want.better;
  if (sum <= room) return want;
  const k = room / sum;
  return { newly_failing: Math.floor(want.newly_failing * k), fixed: Math.floor(want.fixed * k), worse: Math.floor(want.worse * k), better: Math.floor(want.better * k) };
}

const KIND_ORDER: ChangeKind[] = ["newly_failing", "fixed", "worse", "better"];
const SEV_RANK: Record<string, number> = { critical: 0, high: 1, medium: 2, low: 3 };

/** The rules of each object in the fixture run (library.json), so a change names a rule the engine has. */
const RULES_OF: Record<string, LibraryRule[]> = LIBRARY.reduce<Record<string, LibraryRule[]>>((m, r) => ((m[r.module] ??= []).push(r), m), {});

function changesFor(ka: number, kb: number): Record<ChangeKind, CheckChange[]> {
  const out: Record<ChangeKind, CheckChange[]> = { newly_failing: [], fixed: [], worse: [], better: [] };
  for (const mod of MODULES) {
    // Each kind takes its own rules of the object, in id order, so no rule changes two ways at once.
    const pool = (RULES_OF[mod] ?? []).filter((r) => r.severity !== "critical");
    let next = 0;
    for (const kind of KIND_ORDER) {
      const n = countsFor(mod, ka, kb)[kind];
      for (let i = 0; i < n && next < pool.length; i++, next++) {
        const r = pool[next];
        const base = 40 + ((i * 37 + next * 11) % 400);
        const [v1, v2] = kind === "newly_failing" ? [0, base] : kind === "fixed" ? [base, 0] : kind === "worse" ? [base, base * 2 + 30] : [base * 2 + 30, base];
        out[kind].push({ check_id: r.check_id, module: mod, severity: r.severity, message: r.name, v1_affected: v1, v2_affected: v2 });
      }
    }
  }
  for (const kind of KIND_ORDER) out[kind].sort((x, y) => SEV_RANK[x.severity] - SEV_RANK[y.severity] || x.check_id.localeCompare(y.check_id));
  return out;
}

function plural(n: number, word: string): string {
  return n === 1 ? `${n} ${word}` : `${n} ${word}s`;
}

export function fixtureCompare(a: string, b: string): CompareSummary {
  const ka = numberOf(a);
  const kb = numberOf(b);
  if (!RUNS.some((r) => r.id === a) || !RUNS.some((r) => r.id === b)) throw new FixtureNotFound(`/runs/${a}/vs/${b}/summary`);
  const objects: CompareObject[] = MODULES.map((module) => {
    const before = side(module, ka);
    const after = side(module, kb);
    return { module, label: L.objects.find((o) => o.module === module)?.label ?? module, before, after, score_change: r1((after.score ?? 0) - (before.score ?? 0)), ...countsFor(module, ka, kb) };
  });
  const sum = (key: ChangeKind) => objects.reduce((n, o) => n + (key === "newly_failing" ? o.newly_failing : o[key]), 0);
  const total = (s: "before" | "after") => objects.reduce((n, o) => n + (o[s]?.records_checked ?? 0), 0);
  const added = (k: number) => (k >= 8 ? 0 : k === 7 ? 5 : 11);
  const addedBetween = Math.max(0, added(ka) - added(kb));
  const compared = MODULES.reduce((n, m) => n + rulesAt(m, Math.min(ka, kb)), 0);
  const since = `${state.baseline === a ? "the baseline" : "the earlier run"} of ${formatDate(RUNS.find((r) => r.id === a)!.run_at, "date")}`;
  const method =
    `Rules are compared on the common set: the ${plural(compared, "rule")} that ran cleanly in both runs. ` +
    (addedBetween ? `${plural(addedBetween, "rule")} added since ${since} ${addedBetween === 1 ? "is" : "are"} excluded. ` : `No rules were added since ${since}. `) +
    "A rule counts as changed when it flips between failing no records and some, or fails at least 10% and 10 records more or fewer.";
  return {
    a: { id: a, run_at: RUNS.find((r) => r.id === a)!.run_at, label: null },
    b: { id: b, run_at: RUNS.find((r) => r.id === b)!.run_at, label: null },
    objects,
    totals: { records_checked_before: total("before"), records_checked_after: total("after"), newly_failing: sum("newly_failing"), fixed: sum("fixed"), worse: sum("worse"), better: sum("better"), rules_compared: compared, rules_added: addedBetween, rules_dropped: 0 },
    method,
  };
}

const r2 = (n: number) => Math.round(n * 100) / 100;

/** GET /runs/{a}/vs/{b}/score-delta: the fixture's rule changes weighted by records moved; a reweighting row makes the sum exact. */
export function fixtureScoreDelta(a: string, b: string, module: string): ScoreDelta {
  const ka = numberOf(a);
  const kb = numberOf(b);
  if (!RUNS.some((r) => r.id === a) || !RUNS.some((r) => r.id === b) || !MODULES.includes(module)) throw new FixtureNotFound(`/runs/${a}/vs/${b}/score-delta`);
  const sa = shownAt(module, ka);
  const sb = shownAt(module, kb);
  const rawMove = r2(measuredAt(module, kb) - measuredAt(module, ka));
  const sign: Record<ChangeKind, number> = { newly_failing: -1, worse: -1, fixed: 1, better: 1 };
  const all = changesFor(ka, kb);
  const rows = KIND_ORDER.flatMap((k) => all[k].filter((c) => c.module === module).map((c) => ({ c, k })));
  const weight = (x: { c: CheckChange; k: ChangeKind }) => sign[x.k] * Math.abs(x.c.v2_affected - x.c.v1_affected);
  const total = rows.reduce((n, x) => n + Math.abs(weight(x)), 0) || 1;
  const none = { check_id: null, description: null, dimension: null, severity: null, before_failing: null, after_failing: null, before_records: null, after_records: null };
  const contributions: ScoreContribution[] = rows.map((x) => ({
    kind: "failing_records", check_id: x.c.check_id, description: x.c.message, dimension: LIBRARY.find((r) => r.check_id === x.c.check_id)?.dimension ?? null, severity: x.c.severity,
    points: r2((weight(x) / total) * (Math.abs(rawMove) + 1)),
    before_failing: x.c.v1_affected, after_failing: x.c.v2_affected, before_records: recordsAt(module, ka), after_records: recordsAt(module, kb),
  }));
  const moved = r2(contributions.reduce((n, c) => n + c.points, 0));
  if (Math.abs(rawMove - moved) >= 0.005) contributions.push({ ...none, kind: "reweighting", points: r2(rawMove - moved) });
  if (sa.capped || sb.capped) contributions.push({ ...none, kind: "cap", points: r2(sb.score - sa.score - rawMove) });
  contributions.sort((x, y) => Math.abs(y.points) - Math.abs(x.points));
  const byDim = new Map<string, number>();
  for (const c of contributions) if (c.dimension) byDim.set(c.dimension, r2((byDim.get(c.dimension) ?? 0) + c.points));
  const delta = r2(sb.score - sa.score);
  const sum = r2(contributions.reduce((n, c) => n + c.points, 0));
  const label = L.objects.find((o) => o.module === module)?.label ?? module;
  const sentences = [`${label} ${delta >= 0 ? "rose" : "fell"} from ${sa.score.toFixed(2)} to ${sb.score.toFixed(2)}, a change of ${Math.abs(delta).toFixed(2)} points.`].concat(
    contributions.slice(0, 3).map((c) => `${c.check_id ?? c.kind} ${c.points > 0 ? "added" : "cost"} ${Math.abs(c.points).toFixed(2)} points.`),
  );
  return {
    module, label, before: sa.score, after: sb.score, delta, contributions,
    cap_before: { capped: sa.capped, reason: sa.capped ? "critical rule breach" : null, rules: [] },
    cap_after: { capped: sb.capped, reason: sb.capped ? "critical rule breach" : null, rules: [] },
    by_dimension: [...byDim].map(([dimension, points]) => ({ dimension, points })).sort((x, y) => Math.abs(y.points) - Math.abs(x.points)),
    sum, residual: r2(delta - sum), tolerance: 0.05, within_tolerance: Math.abs(delta - sum) <= 0.05, reproduced: true,
    rules_changed: false, rules_added: 0, rules_removed: 0, logic_changed: [],
    narrative: { source: "template", sentences, dropped: 0 },
  };
}

function fixtureVersionCompare(v1: string, v2: string, module?: string): VersionCompare {
  const ka = numberOf(v1);
  const kb = numberOf(v2);
  const all = changesFor(ka, kb);
  const checks = module ? (Object.fromEntries(Object.entries(all).map(([k, v]) => [k, v.filter((c) => c.module === module)])) as typeof all) : all;
  return { v1: head(ka), v2: head(kb), delta: {}, checks };
}

// ── Jobs ─────────────────────────────────────────────────────────────────────────────────────

const unix = (iso: string) => Math.floor(new Date(iso).getTime() / 1000);

function stages(kind: string, current: string | null, failed = false): JobStage[] {
  const plan: Record<string, [string, string][]> = {
    extraction: [["connect", "Connecting"], ["read", "Reading tables"], ["store", "Storing data"], ["register", "Registering version"], ["analyse", "Analysis"]],
    analysis: [["load", "Loading data"], ["checks", "Running checks"], ["insights", "AI insights"], ["report", "Building report"]],
    config_load: [["connect", "Connecting"], ["read", "Reading configuration"], ["store", "Storing snapshot"], ["derive", "Deriving flows"]],
  };
  let seen = current === null;
  return plan[kind].map(([id, label]) => {
    if (id === current) {
      seen = true;
      return { id, label, status: failed ? "failed" : "running" };
    }
    return { id, label, status: seen ? "queued" : "done" } as JobStage;
  });
}

const done = (kind: string): JobStage[] => stages(kind, null).map((s) => ({ ...s, status: "done" as const }));

const TABLES_ECC: JobTable[] = [
  { table: "MARA", path: "table_reader", status: "live", rows: 61816, expected: 61816 },
  { table: "MARC", path: "table_reader", status: "live", rows: 148230, expected: 148230 },
  { table: "MBEW", path: "table_reader", status: "live", rows: 96104, expected: 96104 },
  { table: "BUT000", path: "table_reader", status: "live", rows: 48210, expected: 48210 },
  { table: "LFA1", path: "table_reader", status: "live", rows: 12884, expected: 12884 },
];

function jobs(): Job[] {
  const list: Job[] = [...state.started];
  if (fixtureParam("job") === "running") {
    const now = Math.floor(Date.now() / 1000);
    list.push({
      id: "dl-e0000000-0000-4000-8000-0000000000e1",
      kind: "extraction",
      status: "running",
      label: "Material master",
      stage: "read",
      stages: stages("extraction", "read"),
      percent: 42,
      rows_done: 168400,
      rows_total: 400662,
      message: "Reading MARC",
      tables: [
        { table: "MARA", status: "live", rows: 61816, expected: 61816, path: "odp", provider: "0MATERIAL_ATTR" },
        { table: "MARC", status: "running", rows: 106584, expected: 148230, path: "table_reader" },
        { table: "MBEW", status: "queued", rows: 0, expected: 96104, path: "table_reader" },
      ],
      error: null,
      result: null,
      started_at: now - 190,
      updated_at: now,
      finished_at: null,
      system_id: ECC.id,
      version_id: "e0000000-0000-4000-8000-0000000000e1",
      modules: ["material_master"],
    });
  }
  if (fixtureParam("job") === "queued" || fixtureParam("queue") === "busy") {
    // Step 10: a queued analysis with its place in the queue (GET /jobs carries queue_position on queued jobs).
    const now = Math.floor(Date.now() / 1000);
    list.push({
      id: "an-q0000000-0000-4000-8000-0000000000q1",
      kind: "analysis",
      status: "queued",
      label: "Material master",
      stage: null,
      stages: stages("analysis", null).map((s) => ({ ...s, status: "queued" as const })),
      percent: 0,
      rows_done: 0,
      rows_total: 0,
      message: "Waiting for a worker",
      tables: [],
      error: null,
      result: null,
      started_at: now - 40,
      updated_at: now - 40,
      finished_at: null,
      system_id: ECC.id,
      modules: ["material_master"],
      queue_position: 2,
    });
  }
  const R8 = RUNS[0].id;
  list.push(
    {
      id: `dl-failed-sf`,
      kind: "extraction",
      status: "failed",
      label: "Employee Central",
      stage: "connect",
      stages: stages("extraction", "connect", true),
      percent: 0,
      rows_done: 0,
      rows_total: 0,
      message: "",
      tables: [{ table: "EmpEmployment", status: "failed", rows: 0, expected: null }],
      error: "OData refused credentials (HTTP 401). Check the client id and secret in the system settings.",
      result: null,
      started_at: unix("2026-07-30T09:12:00Z"),
      updated_at: unix("2026-07-30T09:12:04Z"),
      finished_at: unix("2026-07-30T09:12:04Z"),
      system_id: SF.id,
      modules: ["employee_central"],
      retry: state.retried.has("dl-failed-sf") ? undefined : { via: "extract", body: { system_id: SF.id, modules: ["employee_central"] } },
    },
    {
      id: `dl-failed-ecc`,
      kind: "extraction",
      status: state.retried.has("dl-failed-ecc") ? "queued" : "failed",
      label: "Material master",
      stage: "pull",
      stages: stages("extraction", "pull", true),
      percent: 38,
      rows_done: 120000,
      rows_total: 316000,
      message: "",
      tables: [{ table: "MARA", status: "done", rows: 120000, expected: 120000 }],
      error: state.retried.has("dl-failed-ecc") ? null : "The worker restarted during the pull.",
      result: null,
      started_at: unix("2026-07-30T08:00:00Z"),
      updated_at: unix("2026-07-30T08:20:00Z"),
      finished_at: state.retried.has("dl-failed-ecc") ? null : unix("2026-07-30T08:20:00Z"),
      system_id: ECC.id,
      modules: ["material_master"],
      checkpoint: { MARA: { rows: 120000, path: "stage/MARA" } },
    },
    {
      id: R8,
      kind: "analysis",
      status: "completed",
      label: "Analysis | ECC production",
      stage: null,
      stages: done("analysis"),
      percent: 100,
      rows_done: 400662,
      rows_total: 400662,
      message: "",
      tables: [],
      error: null,
      result: null,
      started_at: unix("2026-07-31T05:05:18Z"),
      updated_at: unix("2026-07-31T05:17:00Z"),
      finished_at: unix("2026-07-31T05:17:00Z"),
      system_id: ECC.id,
      version_id: R8,
    },
    {
      id: `dl-${R8}`,
      kind: "extraction",
      status: "completed",
      label: "Material master, Business partner and 13 more",
      stage: null,
      stages: done("extraction"),
      percent: 100,
      rows_done: 400662,
      rows_total: 400662,
      message: "",
      tables: TABLES_ECC,
      error: null,
      result: null,
      started_at: unix("2026-07-31T04:29:40Z"),
      updated_at: unix("2026-07-31T04:41:00Z"),
      finished_at: unix("2026-07-31T04:41:00Z"),
      system_id: ECC.id,
      version_id: R8,
      modules: MODULES,
    },
    {
      id: "cl-ecc",
      kind: "config_load",
      status: "completed",
      label: "Configuration | ECC production",
      stage: null,
      stages: done("config_load"),
      percent: 100,
      rows_done: 0,
      rows_total: 0,
      message: "",
      tables: [],
      error: null,
      result: null,
      started_at: unix("2026-07-27T06:00:00Z"),
      updated_at: unix("2026-07-27T06:03:20Z"),
      finished_at: unix("2026-07-27T06:03:20Z"),
      system_id: ECC.id,
    },
  );
  const now = Math.floor(Date.now() / 1000);
  return list.map((j) => (cancelled.has(j.id) ? { ...j, status: "cancelled" as const, message: "Cancelled", finished_at: now, updated_at: now } : j));
}

/** A job a fixture write started: queued, nothing read yet. */
function startedJob(kind: Job["kind"], id: string, label: string, systemId: string, modules?: string[]): Job {
  const now = Math.floor(Date.now() / 1000);
  return { id, kind, status: "queued", label, stage: null, stages: stages(kind === "config_sync" ? "config_load" : kind, null).map((s) => ({ ...s, status: "queued" as const })), percent: 0, rows_done: 0, rows_total: 0, message: "Queued", tables: [], error: null, result: null, started_at: now, updated_at: now, finished_at: null, system_id: systemId, modules };
}

// ── Systems ──────────────────────────────────────────────────────────────────────────────────

export function systemsExtended(): SAPSystemExtended[] {
  const base = { sysnr: null, username: null, company_id: null, auth_type: null, token_url: null, description: null, is_active: true, config_last_synced_at: null, config_sync_status: null, created_at: "2026-03-16T08:00:00Z", updated_at: "2026-07-31T04:41:00Z", last_sync_at: null, last_sync_status: null, discovery_status: null, discovered_at: null, base_url: null, host: null, last_health_check: null, sap_release: null, last_analysis_at: null, role: "source", target_system_id: null, extraction_path: "table_reader", read_function: null } as const;
  return [
    { ...base, id: ECC.id, name: ECC.name, system_type: "ecc", host: "ecc-prd.example.internal", client: "100", sysnr: "00", auth_type: "rfc", environment: "PRD", health_status: "healthy", health_message: "RFC connection succeeded (client 100, 41 ms)", last_health_check: "2026-08-13T06:30:00Z", config_last_synced_at: "2026-07-27T06:03:20Z", config_sync_status: "completed", last_sync_at: "2026-07-31T04:41:00Z", last_sync_status: "completed" },
    { ...base, id: S4.id, name: S4.name, system_type: "s4hana_onprem", host: "s4-sbx.example.internal", client: "200", sysnr: "00", auth_type: "rfc", extraction_path: "auto", read_function: "auto", environment: "QAS", health_status: "healthy", health_message: "RFC connection succeeded (client 200, 55 ms)", last_health_check: "2026-08-13T06:30:00Z", last_sync_at: "2026-07-29T22:10:00Z", last_sync_status: "completed" },
    { ...base, id: SF.id, name: SF.name, system_type: "successfactors", client: null, base_url: "https://api.example.successfactors.com/odata/v2", company_id: "MERIDIANDEMO", auth_type: "oauth2_client_credentials", environment: "PRD", health_status: "auth_failed", health_message: "OData refused credentials (HTTP 401)", last_health_check: "2026-07-30T09:12:04Z" },
    { ...base, id: S4C_ID, name: "S/4HANA Cloud test tenant", system_type: "s4hana_cloud", client: null, base_url: "https://s4c-test.example.com", auth_type: "oauth2_client_credentials", environment: "QAS", role: "target", health_status: "healthy", health_message: "OData answered (HTTP 200)", last_health_check: "2026-08-03T08:00:00Z" },
    { ...base, id: CNQ_ID, name: "Concur implementation entity", system_type: "concur", client: null, base_url: "https://us2.api.concursolutions.example", auth_type: "oauth2_client_credentials", environment: "QAS", role: "target", health_status: "healthy", health_message: "REST answered (HTTP 200)", last_health_check: "2026-08-04T08:00:00Z" },
  ];
}

const TABLES: Record<string, string[]> = {
  material_master: ["MARA", "MAKT", "MARC", "MBEW"],
  business_partner: ["BUT000", "ADRC", "DFKKBPTAXNUM"],
  accounts_payable: ["LFA1", "LFB1", "LFBK"],
  accounts_receivable: ["KNA1", "KNB1", "KNVV"],
  fi_gl: ["SKA1", "SKB1"],
  asset_accounting: ["ANLA", "ANLB"],
  controlling: ["CSKS", "CEPC"],
  mm_purchasing: ["EKKO", "EKPO", "EINA"],
  sd_sales_orders: ["VBAK", "VBAP"],
};

export function objectsOf(systemId: string): { system_type: string; objects: SystemObject[] } {
  const sys = systemsExtended().find((s) => s.id === systemId);
  if (!sys) throw new FixtureNotFound(`/systems/${systemId}/objects`);
  const analysed = systemId === ECC.id;
  return {
    system_type: sys.system_type,
    objects: systemId === SF.id
      ? SF_RUN.cells.map((c) => ({ object: c.module, tables: [], config_tables: [], scope_filters: [], date_window: [], last_download: { version_id: SF_RUN.run_id, at: SF_RUN.run_at, status: "complete", records: c.records_checked ?? 0 } }))
      : MODULES.map((module) => ({
          object: module,
          tables: TABLES[module] ?? [],
          config_tables: [],
          scope_filters: [],
          date_window: [],
          last_download: analysed || systemId === S4.id ? { version_id: analysed ? RUNS[0].id : "s4-extract", at: analysed ? "2026-07-31T04:41:00Z" : "2026-07-29T22:10:00Z", status: "complete", records: recordsAt(module, 8) } : null,
        })),
  };
}

function extractionsOf(systemId: string): { versions: SystemVersion[]; download: null } {
  if (systemId === ECC.id) {
    const versions = [8, 7, 6, 5, 4, 3, 2, 1].map<SystemVersion>((k) => {
      const run = RUNS[RUNS.length - k];
      return {
        id: run.id,
        run_at: run.run_at,
        label: null,
        status: "complete",
        objects: MODULES,
        scope: {},
        records: Object.fromEntries(MODULES.map((m) => [m, recordsAt(m, k)])),
        analysed_at: run.run_at,
        rule_set: `${rulesAt("material_master", k)} rules on Material master`,
        baseline: state.baseline === run.id,
        analysable: true,
        dqs: Object.fromEntries(MODULES.map((m) => [m, shownAt(m, k).score])),
        field_status: [],
        extraction_complete: true,
        coverage: { read: 31, issues: [] },
        outliers: {},
      };
    });
    return { versions, download: null };
  }
  if (systemId === S4.id) {
    return {
      versions: [
        { id: "s4-extract", run_at: "2026-07-29T22:10:00Z", label: null, status: "extracted", objects: ["material_master", "business_partner"], scope: {}, records: { material_master: 142310, business_partner: 70170 }, analysed_at: null, rule_set: null, baseline: false, analysable: true, dqs: {}, field_status: [], extraction_complete: true, coverage: { read: 9, issues: [] }, outliers: {} },
      ],
      download: null,
    };
  }
  return { versions: [], download: null };
}

export function profilesOf(systemId: string): SyncProfile[] {
  if (systemId === ECC.id) {
    return [
      { id: "p-ecc-1", system_id: ECC.id, domain: "material_master", tables: ["MARA", "MAKT", "MARC", "MBEW"], schedule_cron: "0 4 * * 1", active: true, last_run_at: "2026-07-31T04:41:00Z", next_run_at: "2026-08-14T04:00:00Z", extraction_mode: "delta" },
      { id: "p-ecc-2", system_id: ECC.id, domain: "business_partner", tables: ["BUT000", "ADRC"], schedule_cron: "0 4 * * 1", active: true, last_run_at: "2026-07-31T04:41:00Z", next_run_at: "2026-08-14T04:00:00Z", extraction_mode: "full" },
    ];
  }
  if (systemId === S4.id) {
    return [{ id: "p-s4-1", system_id: S4.id, domain: "material_master", tables: ["MARA", "MARC"], schedule_cron: null, active: false, last_run_at: "2026-07-29T22:10:00Z", next_run_at: null, extraction_mode: "full" }];
  }
  return [];
}

/** GET /systems/{id}/runs: the sync runs of the system's profiles, newest first. */
export function syncRunsOf(systemId: string) {
  return profilesOf(systemId).flatMap((p, i) => [
    { id: `sr-${p.id}-b`, profile_id: p.id, started_at: "2026-07-31T04:00:00Z", completed_at: "2026-07-31T04:41:00Z", rows_extracted: 142310 - i * 70000, findings_delta: -214, golden_records_updated: 0, status: "completed", error_detail: null, ai_quality_score: 0.82 },
    { id: `sr-${p.id}-a`, profile_id: p.id, started_at: "2026-07-24T04:00:00Z", completed_at: "2026-07-24T04:12:00Z", rows_extracted: 0, findings_delta: 0, golden_records_updated: 0, status: "failed", error_detail: "RFC connection timed out.", ai_quality_score: null },
  ]).sort((a, b) => b.started_at.localeCompare(a.started_at));
}

function configLoadOf(systemId: string): ConfigLoad | { status: "never_loaded" } {
  if (systemId !== ECC.id) return { status: "never_loaded" };
  return {
    load_id: "load-ecc-1",
    system_id: ECC.id,
    system_type: "ecc",
    role: "source",
    origin: "manual",
    status: "completed",
    error: null,
    created_at: "2026-07-27T06:00:00Z",
    finished_at: "2026-07-27T06:03:20Z",
    flows_derived: true,
    config_status: "with_gaps",
    areas: [],
    areas_loaded: 11,
    areas_total: 12,
    current_area: null,
    summary: { loaded: 214, empty: 9, failed: 2, not_available: 6 },
    objects: [],
    history: { source: "CDHDR", table_logging_off: false, detail: "Change documents read for 90 days", available: true },
  };
}

// ── The router and the writes ────────────────────────────────────────────────────────────────

/** GET /versions/{id}/extract-target: one template filled, one skipped (a delta run), one failed. */
function fixtureExtractTarget() {
  return {
    target_system_id: "sys-target",
    templates: [
      { module: "material_master", template_id: "tpl-1", template_name: "Material load v2", status: "filled", format: "xlsx", filled_at: "2026-07-30T09:20:00Z", summary: { rows: 120, ready: 112, held: 8, cleansed: 14, stale_fixes: 2 }, download_url: "/x" },
      { module: "customer_master", template_id: "tpl-2", template_name: "Customer load", status: "skipped", error: "delta run; refill from full version" },
      { module: "employee_central", template_id: "tpl-3", template_name: "Employee load", status: "failed", error: "No mapped columns" },
    ],
  };
}

/** GET /jobs/active/progress: the newest generated run, mid-analysis, so the shell hairline has something to draw. */
function fixtureLiveRun() {
  const now = Math.floor(Date.now() / 1000);
  return {
    id: "an-f0000000-0000-4000-8000-000000000500",
    kind: "analysis",
    label: "Material master",
    status: "running",
    state: "running",
    pct: 58,
    determinate: true,
    stage: "checks",
    stage_index: 1,
    stage_count: 3,
    stages: [
      { id: "load", label: "Load data", status: "done" },
      { id: "checks", label: "Run checks", status: "running" },
      { id: "report", label: "Build report", status: "queued" },
    ],
    step: { unit: "rules", done: 1210, total: 2084, pct: 58 },
    parts: [],
    rows: 168400,
    rows_per_min: 9400,
    elapsed_s: 190,
    idle_s: 2,
    eta_s: 140,
    eta_is_estimate: true,
    message: "Running checks",
    error: null,
    started_at: now - 190,
    updated_at: now,
    finished_at: null,
    queue_position: null,
    system_id: "a1b2c3d4-0001-4000-8000-000000000001",
    version_id: "f0000000-0000-4000-8000-000000000500",
    modules: ["material_master"],
  };
}

/** The answer to one step 3 read, or NONE when the path is not one of this step's. */
export function runsFixtureResponse(path: string, params: Params): unknown {
  if (path === "/runs/compare") return fixtureMultiCompare(String(params.runs ?? "").split(","), String(params.module ?? ""));
  if (path === "/runs/rule-trend") return fixtureRuleTrend(String(params.system_id), Number(params.limit ?? 8));
  if (path === "/runs/timeline") return fixtureTimeline(params.system_id ? String(params.system_id) : undefined, Number(params.limit ?? 8), params.module ? String(params.module) : undefined, params.version_id ? String(params.version_id) : undefined);
  const vs = /^\/runs\/([^/]+)\/vs\/([^/]+)\/summary$/.exec(path);
  if (vs) return fixtureCompare(decodeURIComponent(vs[1]), decodeURIComponent(vs[2]));
  const sd = /^\/runs\/([^/]+)\/vs\/([^/]+)\/score-delta$/.exec(path);
  if (sd) return fixtureScoreDelta(decodeURIComponent(sd[1]), decodeURIComponent(sd[2]), String(params.module ?? ""));
  if (path === "/versions/compare") return fixtureVersionCompare(String(params.v1), String(params.v2), params.module ? String(params.module) : undefined);
  if (path === "/versions") return versionsPage(params);
  const ver = /^\/versions\/([^/]+)$/.exec(path);
  if (ver) {
    const id = decodeURIComponent(ver[1]);
    if (id === FAILED_RUN) return failedHead();
    if (id === SF_RUN.run_id) return sfHead();
    if (!RUNS.some((r) => r.id === id)) throw new FixtureNotFound(path);
    return head(numberOf(id));
  }
  const xt = /^\/versions\/([^/]+)\/extract-target$/.exec(path);
  if (xt) return fixtureExtractTarget();
  if (path === "/jobs/active/progress") return { runs: [fixtureLiveRun()] };
  if (path === "/jobs") return { jobs: jobs().slice(0, Number(params.limit ?? 100)) };
  const job = /^\/jobs\/([^/]+)$/.exec(path);
  if (job) {
    const found = jobs().find((j) => j.id === decodeURIComponent(job[1]));
    if (!found) throw new FixtureNotFound(path);
    return found;
  }
  if (path === "/systems") return systemsExtended();
  const sys = /^\/systems\/([^/]+)\/(objects|versions|profiles|runs)$/.exec(path);
  if (sys) {
    const id = decodeURIComponent(sys[1]);
    if (sys[2] === "runs") return syncRunsOf(id).slice(0, Number(params.limit ?? 20));
    return sys[2] === "objects" ? objectsOf(id) : sys[2] === "versions" ? extractionsOf(id) : profilesOf(id);
  }
  const cfg = /^\/connectivity\/config-load\/([^/]+)$/.exec(path);
  if (cfg) return configLoadOf(decodeURIComponent(cfg[1]));
  return runOpsFixtureResponse(path, params);
}

/** What each write answers in fixture mode, with the state change it would make. */
export function fixtureAction(name: string, args: Record<string, unknown>): unknown {
  switch (name) {
    case "pin": {
      const id = String(args.id);
      state.baseline = args.pinned ? id : null;
      return { version_id: id, baseline: Boolean(args.pinned) };
    }
    case "archive": {
      const keep = Number(args.keepLatest);
      const newestFirst = versionsPage({ include_archived: false, limit: 200 }).versions.map((v) => v.id);
      const hide = newestFirst.slice(keep);
      hide.forEach((id) => state.archived.add(id));
      return { archived: hide.length };
    }
    case "restore": {
      const n = state.archived.size;
      state.archived = new Set();
      return { restored: n };
    }
    case "analyse": {
      const id = String(args.versionId);
      state.started.unshift(startedJob("analysis", id, "Analysis | ECC production", ECC.id));
      return { version_id: id, job_id: id, status: "pending" };
    }
    case "download":
      return { ok: true };
    case "split-scope": {
      const scopes = [{ plants: ["P100", "P200"] }, { plants: ["P300", "P400"] }];
      return { split_by: "plants", scopes, tables: ["MARC"],
               ...(args.start ? { downloads: scopes.map((_, i) => ({ job_id: `dl-split-${i + 1}`, version_id: `split-${i + 1}` })) } : {}) };
    }
    case "rename": {
      const id = String(args.id);
      state.labels[id] = String(args.label);
      return { id, label: state.labels[id] };
    }
    case "rerun_agents": {
      const id = String(args.id);
      const job = `agents-${id.slice(-6)}`;
      state.started.unshift(startedJob("analysis", job, "Agents | ECC production", ECC.id));
      return { version_id: id, job_id: job, status: "agents_enqueued" };
    }
    case "finding_records": {
      const total = 137;
      const limit = Number(args.limit ?? 100);
      const offset = Number(args.offset ?? 0);
      const records = Array.from({ length: Math.max(0, Math.min(limit, total - offset)) }, (_, i) => {
        const n = offset + i + 1;
        return { record_key: `MAT${100000 + n}`, grain: "MARA", module: "material_master", field_values: { MTART: n % 3 ? "ROH" : "FERT", MEINS: n % 5 ? "EA" : "", MATKL: `00${(n % 4) + 1}` }, value_labels: n % 3 ? { MTART: "Raw material" } : { MTART: "Finished product" } };
      });
      return { version_id: String(args.versionId), check_id: String(args.checkId), total, records };
    }
    case "cancel": {
      const id = String(args.id);
      const j = jobs().find((x) => x.id === id);
      if (!j) throw new FixtureNotFound(`/jobs/${id}/cancel`);
      if (j.status !== "queued" && j.status !== "running") throw Object.assign(new Error("This job has already finished"), { status: 409, response: { status: 409, data: { detail: "This job has already finished" } } });
      cancelled.add(id);
      return { id, status: "cancelled", cancelled_by_label: "Fixture user", cancelled_at: Math.floor(Date.now() / 1000), tasks_revoked: null };
    }
    case "retry": {
      const id = String(args.id);
      state.retried.add(id);
      const next = `dl-retry-${id.slice(-6)}`;
      state.started.unshift(startedJob("extraction", next, "Employee Central", SF.id, ["employee_central"]));
      return { job_id: next, status: "queued" };
    }
    case "resume": {
      const id = String(args.id);
      state.retried.add(id);
      return { job_id: id, status: "queued" };
    }
    case "test": {
      const id = String(args.id);
      state.tested[id] = true;
      const s = systemsExtended().find((x) => x.id === id);
      if (id === SF.id) return { connected: false, message: "OData refused credentials (HTTP 401). Check the client id and secret in the system settings." };
      return { connected: true, message: `${s?.system_type === "ecc" || s?.system_type === "s4hana_onprem" ? "RFC connection" : "OData connection"} to ${s?.name ?? "the system"} succeeded (client ${s?.client ?? "n/a"}, ${id === ECC.id ? 41 : 55} ms).` };
    }
    case "config-load": {
      const id = `cl-new-${String(args.id).slice(-4)}`;
      state.started.unshift(startedJob("config_load", id, "Configuration", String(args.id)));
      return { job_id: id, load_id: "load-new", status: "queued" };
    }
    case "extract": {
      const id = "dl-e0000000-0000-4000-8000-0000000000e2";
      state.started.unshift(startedJob("extraction", id, "Extraction", String(args.id), (args.objects as string[]) ?? []));
      return { job_id: id, status: "queued" };
    }
    default:
      throw new FixtureNotFound(`action ${name}`);
  }
}

// ── Run steps, record-level compare and the objects monitor ──────────────────────────────────

/** GET /runs/{id}/steps: the analysis steps with their timings; the failed run stops at the checks with its error. */
function stepsOf(requested: string) {
  const id = canon(requested);
  const run = id === FAILED_RUN ? { run_at: "2026-07-30T09:12:00Z" } : RUNS.find((r) => r.id === id);
  if (!run) throw new FixtureNotFound(`/runs/${id}/steps`);
  const plan: [string, number][] = [["Load data", 41_000], ["Run checks", 512_000], ["Insights", 96_000], ["Build report", 28_000]];
  let at = Date.parse(run.run_at);
  const steps = [];
  for (const [i, [name, ms]] of plan.entries()) {
    const broken = id === FAILED_RUN && i === 1;
    if (id === FAILED_RUN && i > 1) break;
    steps.push({ step_number: i + 1, step_name: name, status: broken ? "failed" : "completed", started_at: new Date(at).toISOString(), finished_at: new Date(at + ms).toISOString(), duration_ms: ms, error_detail: broken ? "Rule MM-014 could not run: column MARC.DISMM is missing from the stored data." : null });
    at += ms;
  }
  return { version_id: requested, steps };
}

/** GET /versions/compare/records: counts of records newly failing, fixed and still failing per check, from the check changes. */
function compareRecords(v2: string, v1: string | undefined) {
  const ka = v1 ? numberOf(v1) : Math.max(1, numberOf(v2) - 1);
  const kb = numberOf(v2);
  const all = changesFor(ka, kb);
  const rows = KIND_ORDER.flatMap((kind) =>
    all[kind].map((c, i) => ({
      check_id: c.check_id,
      module: c.module,
      severity: c.severity,
      new: kind === "newly_failing" ? c.v2_affected : 0,
      resolved: kind === "fixed" ? c.v1_affected : 0,
      persisting: kind === "worse" || kind === "better" ? Math.min(c.v1_affected, c.v2_affected) : 0,
      comparable: i % 9 !== 8,
    })),
  );
  rows.sort((a, b) => b.new - a.new || b.persisting - a.persisting || a.check_id.localeCompare(b.check_id));
  const totals = rows.filter((r) => r.comparable).reduce((t, r) => ({ new: t.new + r.new, resolved: t.resolved + r.resolved, persisting: t.persisting + r.persisting }), { new: 0, resolved: 0, persisting: 0 });
  return { v1: v1 ?? RUNS[RUNS.length - ka].id, v2, totals, checks: rows };
}

function compareKeys(checkId: string, params: Params) {
  const v2 = String(params.v2);
  const v1 = params.v1 ? String(params.v1) : undefined;
  const change = (["new", "resolved", "persisting"].includes(String(params.change)) ? String(params.change) : "new") as "new" | "resolved" | "persisting";
  const row = compareRecords(v2, v1).checks.find((c) => c.check_id === checkId);
  if (!row) throw new FixtureNotFound(`/versions/compare/records/${checkId}`);
  const seed = [...checkId].reduce((n, ch) => n + ch.charCodeAt(0), 0);
  const keys = Array.from({ length: Math.min(row[change], 2500) }, (_, i) => String(1_000_000 + ((seed * 7919 + i * 104_729) % 8_999_999)).padStart(10, "0"));
  const q = String(params.search ?? "").toLowerCase();
  const hits = q ? keys.filter((k) => k.includes(q)) : keys;
  const offset = Number(params.offset ?? 0);
  return { v1: v1 ?? "", v2, change, record_keys: hits.slice(offset, offset + Number(params.limit ?? 100)) };
}

const FRESH: Record<string, "fresh" | "due" | "stale" | "failed" | "paused" | "manual"> = { material_master: "fresh", business_partner: "fresh", accounts_payable: "due", accounts_receivable: "stale", fi_gl: "paused", asset_accounting: "manual" };

function monitorOf(module: string) {
  const i = MODULES.indexOf(module);
  if (i < 0) throw new FixtureNotFound(`/objects/${module}/monitor`);
  const freshness = FRESH[module] ?? (i % 5 === 4 ? "failed" : "fresh");
  const manual = freshness === "manual";
  const counts = countsFor(module, 6, 8);
  const rules = changesFor(6, 8);
  const failing = rules.newly_failing.filter((c) => c.module === module);
  const fixed = rules.fixed.filter((c) => c.module === module);
  return {
    module,
    system_id: ECC.id,
    last_run_at: RUNS[0].run_at,
    last_version_id: RUNS[0].id,
    trigger: manual ? "manual" : "scheduled",
    requested_by_label: manual ? "Fixture user" : null,
    cadence: { cron: manual ? null : "0 5 * * 1", active: manual ? null : freshness !== "paused", interval_seconds: manual ? null : 604_800, profile_id: manual ? null : "prof-ecc-weekly" },
    next_run_at: manual || freshness === "paused" ? null : "2026-08-07T05:00:00Z",
    freshness,
    baseline: { kind: "pinned" as const, version_id: BASELINE_DEFAULT, run_at: RUNS.find((r) => r.id === BASELINE_DEFAULT)?.run_at ?? null },
    drift: {
      new_failing: counts.newly_failing * 41,
      recovered: counts.fixed * 37,
      newly_failing_rules: failing.map((c) => ({ check_id: c.check_id, severity: c.severity, new: c.v2_affected })),
      recovered_rules: fixed.map((c) => ({ check_id: c.check_id })),
      newly_failing_rule_count: failing.length,
      recovered_rule_count: fixed.length,
    },
  };
}

function runOpsFixtureResponse(path: string, params: Params): unknown {
  const steps = /^\/runs\/([^/]+)\/steps$/.exec(path);
  if (steps) return stepsOf(decodeURIComponent(steps[1]));
  if (path === "/versions/compare/records") return compareRecords(String(params.v2), params.v1 ? String(params.v1) : undefined);
  const keys = /^\/versions\/compare\/records\/([^/]+)$/.exec(path);
  if (keys) return compareKeys(decodeURIComponent(keys[1]), params);
  if (path === "/objects/monitor") return { objects: MODULES.map(monitorOf) };
  const one = /^\/objects\/([^/]+)\/monitor$/.exec(path);
  if (one) return monitorOf(decodeURIComponent(one[1]));
  return NONE;
}
