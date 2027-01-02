/**
 * Meridian's own Aletheia engine sidecar (api/routes/aletheia_engine.py).
 *
 *   GET /aletheia/engine            whether the engine is configured and reachable, its version, licence verdict and usage
 *   GET /insights/engine-drivers    normal ranges and lead/lag links the engine learned from the run trend
 *   GET /aletheia/foresight         composite projection with a 95% band and go-live date, plus engine surprises
 *   GET /aletheia/reason            anomalies and causal risks over the run history, plus the engine's reasoning layer
 *   GET /aletheia/sentinel          per object: spiking novelty, learned drift and the deterministic z-score on the latest run
 *
 * Both answer when the engine is off; the body says why. Only run-level scores and counts reach the engine.
 */
import { v2Get, v2Send } from "./client";

export interface EngineLicence {
  valid: boolean;
  /** False when no licence key is set: the engine then runs unlicensed. */
  licensed: boolean;
  reason: string | null;
  deployment: string | null;
  expires: string | null;
  max_tenants: number | null;
}

export interface EngineStatus {
  configured: boolean;
  live: boolean;
  token_set: boolean;
  tenant: string;
  version: string | null;
  /** The commit the engine image was built from ("unstamped" for a hand build). */
  build: string | null;
  licence: EngineLicence | null;
  usage: { counters?: Record<string, number>; events?: number; first_seen?: string | number | null; last_seen?: string | number | null } | null;
  /** "next": the engine has the routes added after v1.8.0; "1.8.0": it has not; null: unknown (off, or no token). */
  contract: "next" | "1.8.0" | null;
  /** Each engine feature Meridian uses that v1.8.0 lacks: true offered, false needs an engine upgrade, null unknown. */
  features: Record<EngineFeature, boolean | null>;
}

export type EngineFeature = "standing" | "foresight" | "to_learn" | "teach" | "record" | "calibration" | "model_proposals";

/** engine_upgrade_needed: the engine runs v1.8.0 and lacks the route; not_applicable: the engine layer does not fit data quality. */
export type EngineOffReason = "too_few_runs" | "not_configured" | "unreachable" | "no_token" | "licence_invalid" | "engine_error"
  | "engine_upgrade_needed" | "not_applicable";

export interface EngineRange { metric: string; mean: number | null; low: number | null; high: number | null; n: number | null; latest: number | null; outside: boolean }
export interface EngineLink { source: string; target: string; lag: number | null; correlation: number | null }

export interface EngineDrivers {
  labels: Record<string, string>;
  available: boolean;
  reason?: EngineOffReason;
  runs?: number;
  ranges?: EngineRange[];
  links?: EngineLink[];
}

export const getEngineStatus = () => v2Get<EngineStatus>("/aletheia/engine");
export const getEngineDrivers = () => v2Get<EngineDrivers>("/insights/engine-drivers", { limit: 12 });

/** What a result was computed from, how, and how sure it is (0 to 100; null when the method has no single figure). */
export interface Evidence { inputs: string[]; method: string; confidence: number | null; runs?: number | null; first_run?: string | null; last_run?: string | null }
export interface BandPoint { date: string | null; point: number; low: number; high: number }
export type GoLiveStatus = "reached" | "projected" | "not_converging" | "beyond_horizon";
export interface Projection {
  available: boolean;
  reason?: "too_few_runs" | "undated" | null;
  latest?: number | null;
  slope_per_30d?: number | null;
  next?: BandPoint | null;
  go_live?: { status: GoLiveStatus; projected: string | null; earliest: string | null; latest: string | null } | null;
  band?: BandPoint[] | null;
  evidence: Evidence;
}
export interface Surprise { metric: string; version_id: string | null; label: string | null; run_at: string | null; expected: number | null; observed: number | null; z: number | null; severity: "high" | "medium" }
export interface Foresight {
  lineage: string;
  labels: Record<string, string>;
  target: number;
  target_source: "query" | "tenant";
  runs: { version_id: string | null; label: string | null; run_at: string | null; composite: number | null }[];
  projection: Projection;
  engine: {
    available: boolean;
    reason?: EngineOffReason | null;
    normal: { mean: number | null; low: number | null; high: number | null; n: number | null; latest: number | null; outside: boolean | null } | null;
    surprises: Surprise[];
    methodology: string[];
    evidence: Evidence;
    /** Engine main line: the verdict on the retrained world model (bootstrap, adapt with promoted, revert, reuse, restart). */
    promotion?: { action: string | null; promoted: boolean | null; reason: string | null; version: number | null } | null;
    /** Engine main line: surprises checked against the series sent; kept ones are facts naming the run. */
    proposals?: { kept: number; refused: number; refusals: string[] } | null;
  };
}

export const getForesight = () => v2Get<Foresight>("/aletheia/foresight", { limit: 12 });

export interface Anomaly { metric: string; version_id: string | null; label: string | null; run_at: string | null; expected: number | null; observed: number | null; z: number | null; severity: "high" | "medium" }
/** A rule or dimension whose recent change explains part of the composite's movement; effect is in composite points. */
export interface CausalRisk { kind: "rule" | "dimension"; driver: string; name: string; change: number | null; effect: number | null; confidence: number }
export interface Reason {
  lineage: string;
  labels: Record<string, string>;
  runs: { version_id: string | null; label: string | null; run_at: string | null; composite: number | null }[];
  deterministic: { available: boolean; reason?: "too_few_runs" | null; anomalies: Anomaly[]; risks: CausalRisk[]; anomaly_evidence: Evidence; risk_evidence: Evidence };
  /** The engine's own layer. Its request and response contract is not published, so anomalies and risks stay empty until it is. */
  engine: { available: boolean; reason?: EngineOffReason | null; anomalies: Anomaly[]; risks: CausalRisk[]; evidence: Evidence };
}

/** Reasoning over the tenant's run history; narrow it to one run (version_id) or one system (system_id). Aggregates only. */
export const getReason = (p: { version_id?: string; system_id?: string } = {}) => v2Get<Reason>("/aletheia/reason", { limit: 12, ...p });

/** Pattern counts over a rule's listed failing values (shape masks such as "AA9", never a value itself). */
export interface CleaningPattern { listed: number; blank: number; masks: { mask: string; count: number }[]; leading_ws: number; trailing_ws: number; inner_ws: number; case: Record<string, number> }
export type CleaningKind = "auto" | "fill" | "pick" | "review";
/** A fix value Meridian computed locally; confidence is 0 to 100 and covered of base is what it rests on. */
export interface CleaningSuggestion { value: string; source: string; covered: number; base: number; confidence: number; evidence: string }
export interface CleaningItem {
  rule: string; message: string; field: string; field_label: string; severity: string; dimension: string; check_class?: string | null;
  affected: number; total: number; pass_rate?: number | null; kind: string; explanation: string;
  pattern?: CleaningPattern | null; suggestion?: CleaningSuggestion | null;
}
export interface CleaningBatch { id: string; kind: string; field: string; field_label: string; rules: string[]; affected: number; suggested: number; instruction: string; evidence: string }
export interface RuleChange { rule: string; before: number; after: number }
export interface CleaningChanges { available: boolean; previous?: Record<string, unknown> | null; new: RuleChange[]; resolved: RuleChange[]; worse: RuleChange[]; better: RuleChange[]; narrative: string }
export interface RuleRange { rule: string; mean: number | null; low: number | null; high: number | null; n: number | null; latest: number; outside: boolean }
export interface CleaningPlan {
  version_id: string; run_label?: string | null; module: string;
  items: CleaningItem[]; batches: CleaningBatch[]; changes: CleaningChanges;
  engine: { available: boolean; reason?: string | null; runs: number; ranges: RuleRange[]; evidence: Evidence };
}

/** GET /aletheia/cleaning-plan: why each rule fails, the suggested fix, fix batches and what changed since the last run. */
export const getCleaningPlan = (module: string, versionId?: string | null) =>
  v2Get<CleaningPlan>("/aletheia/cleaning-plan", versionId ? { module, version_id: versionId } : { module });

/** Learned value against observed value for one measure on the latest run: z for novelty and unusual, low/high for drift. */
export interface SentinelBasis { metric: string; expected: number | null; observed: number | null; z?: number | null; low?: number | null; high?: number | null }
export type SentinelVerdict = "novel" | "drift" | "unusual" | "steady" | "too_few_runs";
/**
 * The sentinel for one object: does the latest run look like the runs before it? Novelty comes from the engine's spiking
 * encoder (it senses that something is new, never why), drift from the learned normal ranges, unusual from Meridian's
 * own z-score. Each layer answers on its own and says why when it is off.
 */
export interface Sentinel {
  lineage: string;
  labels: Record<string, string>;
  module: string;
  latest: { version_id: string | null; label: string | null; run_at: string | null } | null;
  verdict: SentinelVerdict;
  basis: SentinelBasis[];
  runs: { version_id: string | null; label: string | null; run_at: string | null; composite: number | null }[];
  novelty: { available: boolean; reason?: EngineOffReason | null; surprises: Surprise[]; methodology: string[]; evidence: Evidence };
  drift: { available: boolean; reason?: EngineOffReason | null; ranges: EngineRange[]; evidence: Evidence };
  deterministic: { available: boolean; reason?: "too_few_runs" | null; anomalies: Anomaly[]; evidence: Evidence };
}

/** GET /aletheia/sentinel: novelty, drift and the deterministic check on one object's run trend. Aggregates only. */
export const getSentinel = (module: string) => v2Get<Sentinel>("/aletheia/sentinel", { module, limit: 12 });

/**
 * The engine's fact graph over the records each run sends to the self-hosted sidecar (never to an external model).
 * Every read is filtered to the objects the caller is assigned; withheld counts what was left out.
 */
export interface FactGraph<T> { lineage: string; available: boolean; reason?: EngineOffReason | null; withheld: number; result: T | null }

export interface RecordSend { tenant_id: string; module: string; version_id: string; records: number; total: number; run_at: string | null; written_at: string }
export interface RecordSends { objects: RecordSend[]; switched_off: string[] }

export type StandingStatus = "stands" | "revised" | "withdrawn" | "live" | "unchecked";
export interface StandingAnswer { query: string; said_at: string | number | null; status: StandingStatus; was?: string | null; answer?: string | null; moved?: string[]; why?: string[] }
export interface Standing { checked: number; stands: number; revised: number; withdrawn: number; answers: StandingAnswer[] }

export interface AtRisk { query: string; answer?: string | null; risk: number }
export interface FactForesight { days: number; at_risk: AtRisk[]; unrated: { query: string; watched_days: number }[] }

export interface ToLearn { term: string; questions: number; unlocks?: number; example?: string | null }
export interface FactsToLearn { learn: ToLearn[] }

export interface Fact { fact_id: string; entity: string; attribute: string; value: string | number | boolean | null; source: string; version: number | null; verified_at: string | null }
/** The engine's backtested record for the class of an answer (engine main line): refused when it has been wrong too often. */
export interface FactCalibration {
  class: string; accuracy: number | null; error_rate: number | null; calibrated_confidence: number | null; refused: boolean;
  track_record: { confirmed: number; falsified: number } | null;
}
export interface FactProof {
  answer: string | null; withheld: boolean; confidence?: number | null;
  /** Share of the facts the question needs that the graph holds (ratio 0 to 1), and the gaps. */
  epistemic_coverage?: { ratio: number; matched: number; required: number; gaps: string[]; state: string } | null;
  basis?: string[] | null;
  facts_retrieved: Fact[]; shelf_life?: { expected_days: number | null } | null;
  calibration?: FactCalibration | null;
  /** Notes on what the engine left out; "withheld: ..." explains an answer it refused to give. */
  degraded?: string[] | null;
}
/** A fact-graph node the search matched: its id, label and kind (entity, attribute, value, source). */
export interface FactSearch { results: { id: string; label: string | null; kind: string | null }[] }

export interface RecordAnswer { query: string; answer: string | null; status: StandingStatus; since: number | null; revisions: number }
export interface RecordRetraction { query: string; status: StandingStatus; at: number | null; was: string | null; answer: string | null; moved: string[]; seq: number }
/** The engine's own record (engine main line): answers it stands behind, what it took back, and its hash-chained ledger. */
export interface EngineRecord {
  answers: RecordAnswer[]; retractions: RecordRetraction[];
  looks: { count: number; first: number | null; last: number | null };
  ledger: { entries: number; head: string; verified: boolean | null };
}

export const getEngineRecord = (days = 7) => v2Get<FactGraph<EngineRecord>>("/aletheia/fact-graph/record", { days });
export const getRecordSends = () => v2Get<FactGraph<RecordSends>>("/aletheia/fact-graph/records");
export const getStanding = () => v2Get<FactGraph<Standing>>("/aletheia/fact-graph/standing");
export const getFactForesight = (days = 7) => v2Get<FactGraph<FactForesight>>("/aletheia/fact-graph/foresight", { days });
export const getToLearn = () => v2Get<FactGraph<FactsToLearn>>("/aletheia/fact-graph/learn");
export const searchFacts = (q: string, module?: string) => v2Get<FactGraph<FactSearch>>("/aletheia/fact-graph/search", module ? { q, module } : { q });
export const askFactGraph = (q: string, module?: string) => v2Get<FactGraph<FactProof>>("/aletheia/fact-graph/chat", module ? { q, module } : { q });
/** POST /aletheia/fact-graph/teach: tell the engine which attribute a word means (needs manage_rules). */
export const teachTerm = (body: { term: string; attribute: string; forget?: boolean }) =>
  v2Send<FactGraph<{ ok: boolean; error?: string; known?: string[] }>>("POST", "/aletheia/fact-graph/teach", body);
