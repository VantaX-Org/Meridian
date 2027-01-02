import landscapeJson from "./landscape.json";
import receiptsJson from "./receipts.json";
import workJson from "./work.json";
import runsJson from "./runs.json";
import rulesJson from "./rules.json";
import lineageJson from "./lineage.json";
import guardsJson from "./guards.json";
import sfLandscapeJson from "./sf-landscape.json";
import type { CommandGroup, CommandResult, Landscape, Receipt, RuleRow, RunList, StatusStrip, WorkPage } from "../types";
import { moduleSlug, systemSlug } from "@/lib/v2/score";
import { fixtureParam } from "../fixture";
import { NONE, runsFixtureResponse } from "./runs";
import { objectFixture } from "./object";
import { failingRulesOf } from "./library";
import { fixtureFailingRecords, RECORDS_PAGE } from "@/lib/api/next/failing";
import { mdmFixture, mdmFixtureWrite } from "./mdm";
import * as wf from "./work-fixture";
import * as ap from "./approvals";
import { NOT_MINE, resetSys6b, sys6bRead, sys6bWrite, withSystems } from "./sys6b";
import { NONE_ROLES, resetRolesFixture, rolesFixtureResponse, rolesFixtureWrite } from "./roles";
import { academyAdminRead, academyAdminWrite, NONE_ACADEMY as NONE_ACADEMY_ADMIN } from "./academy-admin";
import { adminFixtureResponse, adminFixtureWrite, fixtureDownload as adminFixtureDownload, NONE_ADMIN } from "./admin";
import { subjectRead, subjectWrite, NONE_SUBJECT } from "./subject-requests";
import { b8Read, NONE_B8 } from "./b8";
import { dqFirewallRead, dqFirewallWrite, NONE_DQ_FIREWALL } from "./dq-firewall";
import { enterpriseFixtureDownload, enterpriseFixtureResponse, enterpriseFixtureWrite, NONE_ENTERPRISE } from "./enterprise";
import { NONE_MOVE, moveRead } from "./move";
import { NONE_STEP9, receiptContractBreaches, resetStep9Fixture, step9Download, step9Read, step9Write, withContractMarks } from "./step9";
import { NONE_REQ, requestsDownload, requestsRead, requestsWrite, resetRequestsFixture } from "./requests";
import { externalDbRead, externalDbWrite, NONE_EXTERNAL_DB } from "./external-db";
import { configDownload, configMatchRead, configRead, configWrite, NONE_CONFIG } from "./config";
import { NONE_SETUP_D, setupDRead, setupDWrite } from "./setup-d";
import { cleaningRead, cleaningWrite, NONE_CLEANING, resetCleaningFixture } from "./cleaning";
import { NONE_FINDINGS, findingsRead, findingsWrite, resetFindingsFixture } from "./findings";
import { ledgerRead, ledgerWrite, NONE_LEDGER, resetLedgerFixture } from "./ledger";
import { NONE_RULE_PRECISION, resetRulePrecisionFixture, rulePrecisionRead, rulePrecisionWrite } from "./rule-precision";
import { NONE_SHADOW, resetShadowFixture, shadowRead, shadowWrite } from "./shadow-load";
import { NONE_READINESS, readinessRead, readinessWrite, resetReadinessFixture } from "./readiness-forecast";
import { NONE_RULE_GATE, resetRuleGateFixture, ruleGateRead, ruleGateWrite } from "./rule-gate";
import { NONE_ATTRIBUTES, attributesRead, attributesWrite, resetAttributesFixture } from "./attributes";
import { NONE_RECORD_CONTRACTS, recordContractsRead, recordContractsWrite, resetRecordContractsFixture } from "./record-contracts";
import { NONE_RULE_PACKS, resetRulePacksFixture, rulePacksRead, rulePacksWrite } from "./rule-packs";
import { NONE_CUTOVER, cutoverDownload, cutoverRead, cutoverWrite, resetCutoverFixture } from "./cutover";
import { NONE_MFA, mfaRead, mfaWrite, resetMfaFixture } from "./mfa";
import { NONE_EVIDENCE_PACK, evidencePackDownload, evidencePackRead, evidencePackWrite, resetEvidencePackFixture } from "./evidence-pack";
import { keyForecastDownload, keyForecastRead, keyForecastWrite, NONE_KEY_FORECAST, resetKeyForecastFixture } from "./key-forecast";
import { NONE_NORMALISATION, normalisationRead, normalisationWrite, resetNormalisationFixture } from "./normalisation";
import { NONE_REPLAY, replayDownload, replayRead, replayWrite, resetReplayFixture } from "./replay";
import { NONE_STEWARDQ, resetStewardQueueFixture, stewardQueueRead, stewardQueueWrite } from "./steward-queue";
import { matchRead, matchWrite, NONE_MATCH } from "./match-rules";
import { mdmHealthRead, NONE_MDM_HEALTH } from "./mdm-health";
import { NONE_WORK_ANALYTICS, workAnalyticsRead } from "./work-analytics";
import { migrationRead, migrationWrite, NONE_MIGRATION } from "./migration";
import { compareRead, compareWrite, NONE_COMPARE } from "./compare";
import { insightsRead, insightsWrite, NONE_INSIGHTS, NONE_INSIGHTS_WRITE } from "./insights";
import { analyticsRead, NONE_ANALYTICS } from "./analytics";
import { NONE_S4, s4Read } from "./s4";
import { NONE_SCORE, scoreRead } from "./score";
import { NONE_RECORDS, recordsRead, recordsWrite } from "./records";
import { designRead, designWrite, NONE_DESIGN } from "./design";
import { depthRead, NONE_DEPTH } from "./depth";
import { linksRead, NONE_LINKS } from "./links";
import { catalogueRead, NONE_CATALOGUE } from "./catalogue";
import { attentionRead, NONE_ATTENTION } from "./attention";
import { materialsRead, NONE_MATERIALS } from "./materials";
import { extensionsRead, NONE_EXTENSIONS } from "./extensions";
import { issuesRead, issuesWrite, NONE_ISSUES, resetIssuesFixture } from "./issues";
import { exceptionsRead, exceptionsWrite, NONE_EXCEPTIONS, resetExceptionsFixture } from "./exceptions";
import { NONE_TRIAGE, resetTriageFixture, triageRead, triageWrite } from "./triage";
import { NONE_EVIDENCE, evidenceRead, evidenceWrite, resetEvidenceFixture } from "./process-evidence";
import { NONE_FIELD_USAGE, fieldUsageRead, fieldUsageWrite, resetFieldUsageFixture } from "./field-usage";
import { NONE_BLAST, blastRead, blastWrite, resetBlastFixture } from "./blast";
import { NONE_PRUNING, pruningRead, pruningWrite, resetPruningFixture } from "./pruning";
import { NONE_BEHAVIOUR, behaviourRead, behaviourWrite } from "./value-behaviour";
import { NONE_EXPOSURE, exposureRead } from "./exposure";
import { NONE_STEWARD, resetStewardFixture, stewardRead, stewardWrite } from "./stewardship";
import { automationRead, NONE_AUTOMATION } from "./automation";
import { NONE_MAINTENANCE, maintenanceRead, maintenanceWrite, resetMaintenanceFixture } from "./maintenance";
import { NONE_ACADEMY, academyRead, academyWrite, resetAcademyFixture } from "./academy";
import { NONE_LLM, llmRead, llmWrite, resetLlmFixture } from "./llm";
import { NONE_PROFILE, profileRead, profileWrite, resetProfileFixture } from "./profile";
import { NONE_SOURCE_CONFIG, sourceConfigRead } from "./source-config";
import { NONE_CONNECTIVITY, connectivityRead, connectivityWrite, resetConnectivityFixture } from "./connectivity";
import { NONE_SYNC_TRIGGER, resetSyncTriggerFixture, syncTriggerRead, syncTriggerWrite } from "./syncTrigger";
import { NONE_SIMULATIONS, simulationsRead, simulationsWrite, resetSimulationsFixture } from "./simulations";
import { miningRead, miningWrite, NONE_MINING } from "./mining";
import { rulePromotionRead, rulePromotionWrite, NONE_RULE_PROMOTION } from "./rulePromotion";
import { ruleImpactWrite, NONE_RULE_IMPACT } from "./ruleImpact";
import { ruleVersionsRead, ruleVersionsWrite, NONE_RULE_VERSIONS } from "./ruleVersions";
import { migrationScenariosRead, NONE_MIGRATION_SCENARIOS } from "./migrationScenarios";
import { survivorshipRead, survivorshipWrite, NONE_SURVIVORSHIP } from "./survivorship";
import { referenceDataRead, referenceDataWrite, NONE_REFERENCE_DATA } from "./reference-data";
import { loadPlanRead, NONE_LOAD_PLAN } from "./load-plan";
import { loadSimulationRead, NONE_LOAD_SIMULATION } from "./load-simulation";
import { processAnalyticsRead, NONE_PROCESS_ANALYTICS } from "./process-analytics";
import { fieldLineageRead, NONE_FIELD_LINEAGE } from "./field-lineage";
import { NONE_PORTFOLIO, portfolioRead, portfolioWrite } from "./portfolio";
import { NONE_WB, wbRead, wbWrite } from "./writeback-requests";
import { survivorshipPreviewWrite, NONE_SURVIVORSHIP_PREVIEW } from "./survivorship-preview";
import { fixDraftsRead, fixDraftsWrite, NONE_FIX_DRAFTS } from "./fixDrafts";
import { dataRequestsRead, dataRequestsWrite, NONE_DATA_REQUESTS } from "./dataRequests";
import { learnedMonitorsRead, learnedMonitorsWrite, NONE_LEARNED_MONITORS } from "./learnedMonitors";
import { anomalyRulesRead, anomalyRulesWrite, NONE_ANOMALY_RULES } from "./anomalyRules";
import { discoveryDownload, discoveryRead, discoveryWrite, NONE_DISCOVERY, resetDiscoveryFixture } from "./discovery";
import { guardDecision, NONE_STEP10, receiptPolicy, resetStep10Fixture, step10Read, step10Write, withPolicyMarks, withSandbox } from "./step10";

/**
 * Fixture answers for the step 0 contract, built from the approved prototype's numbers: 3 systems (ECC production
 * analysed, S/4HANA sandbox extracted, SuccessFactors not extracted), 15 objects on ECC production, Material master at
 * 71.8 measured and 70.0 shown. The capping rules beyond the two the prototype names, and every non-Material-master
 * failing count, are the prototype's inventions in the product's vocabulary: the counts are null there, not made up.
 */
export const landscapeFixture = landscapeJson as unknown as Landscape;
const receipts = receiptsJson as unknown as Record<string, Receipt>;

/** The SuccessFactors system's analysed run (sf-landscape.json, written by scripts/fixture-rules.py): its nine objects. */
export const sfLandscape = sfLandscapeJson as unknown as { system_id: string; run_id: string; run_at: string; objects: Landscape["objects"]; cells: Landscape["cells"] };

/** GET /landscape with the SuccessFactors run: its system analysed, its objects and cells beside ECC production's. */
export function withSuccessFactors(l: Landscape): Landscape {
  const sf = sfLandscape;
  const records = sf.cells.reduce((n, c) => n + (c.records_checked ?? 0), 0);
  const systems = l.systems.map((s) =>
    s.id === sf.system_id ? { ...s, health_status: "auth_failed", state: "analysed" as const, last_extracted_at: sf.run_at, records, latest_run_id: sf.run_id } : s,
  );
  const cells = [...l.cells, ...sf.cells];
  const counts = {
    go: cells.filter((c) => c.verdict === "go").length,
    at_risk: cells.filter((c) => c.verdict === "at-risk").length,
    no_go: cells.filter((c) => c.verdict === "no-go").length,
  };
  const status_strip = {
    ...l.status_strip,
    records_checked: (l.status_strip.records_checked ?? 0) + records,
    rules_measured: (l.status_strip.rules_measured ?? 0) + sf.cells.reduce((n, c) => n + (c.rules_measured ?? 0), 0),
  };
  const sentence = { ...l.sentence, objects: cells.length, held_under_85: cells.filter((c) => (c.score ?? 0) < 85).length };
  return { ...l, systems, objects: [...l.objects, ...sf.objects], cells, counts, status_strip, sentence };
}
const work = workJson as unknown as WorkPage;
const runs = runsJson as unknown as RunList;
const baseRules = (rulesJson as unknown as { rules: RuleRow[] }).rules;

type Params = Record<string, string | number | boolean | undefined>;

class FixtureNotFound extends Error {
  status = 404;
  constructor(path: string) {
    super(`No fixture for ${path}`);
  }
}

/** A deterministic list of `n` rules for the grid check: ids ZR000001 and up, severity and counts spread by index. */
export function syntheticRules(n: number): RuleRow[] {
  const sev: RuleRow["severity"][] = ["critical", "high", "medium", "low"];
  const out: RuleRow[] = [];
  for (let i = 0; i < n; i++) {
    const total = 61816;
    const failing = (i * 7919) % 4000;
    out.push({
      check_id: `ZR${String(i + 1).padStart(6, "0")}`,
      name: `Generated rule ${i + 1}`,
      field: `MARA.F${String((i % 90) + 1).padStart(2, "0")}`,
      severity: sev[i % 4],
      affected_count: failing,
      total_count: total,
      pass_rate: Math.round((1 - failing / total) * 10000) / 100,
      value_at_risk: failing * 38,
    });
  }
  return out;
}

function command(q: string): CommandResult {
  const text = q.trim().toLowerCase();
  const digits = (text.match(/\d+/g) ?? []).join("");
  const ecc = landscapeFixture.systems[0];
  const sys = systemSlug(ecc.name);
  const groups: CommandGroup[] = [];
  const records = work.items.filter((r) => (digits.length >= 2 && r.record_key.includes(digits)) || (text.length >= 2 && (r.name ?? "").toLowerCase().includes(text)));
  const seen = new Set<string>();
  const recItems = records
    .filter((r) => (seen.has(r.record_key) ? false : (seen.add(r.record_key), true)))
    .slice(0, 5)
    .map((r) => ({
      id: `${r.module}:${r.record_key}`,
      title: `Material ${r.record_key.split("=")[1]}: ${r.name ?? ""}`.trim(),
      href: `/o/${sys}/${moduleSlug(r.module)}?open=record:${encodeURIComponent(`${r.module}:${r.record_key}`)}`,
    }));
  if (recItems.length) groups.push({ kind: "record", label: "Records", items: recItems });
  const rules = [...baseRules, ...Object.values(receipts).flatMap((r) => r.breaches.map((b) => ({ check_id: b.check_id, name: b.name })))];
  const seenRule = new Set<string>();
  const ruleItems = rules
    .filter((r) => text.length >= 2 && (r.check_id.toLowerCase().startsWith(text) || r.name.toLowerCase().includes(text)))
    .filter((r) => (seenRule.has(r.check_id) ? false : (seenRule.add(r.check_id), true)))
    .slice(0, 5)
    .map((r) => ({ id: r.check_id, title: `${r.check_id}: ${r.name}`, href: `/?open=rule:${r.check_id}` }));
  if (ruleItems.length) groups.push({ kind: "rule", label: "Rules", items: ruleItems });
  const objItems = landscapeFixture.objects
    .filter((o) => text.length >= 2 && text.split(/\s+/).every((t) => `${o.label} ${ecc.name}`.toLowerCase().includes(t)))
    .slice(0, 5)
    .map((o) => ({ id: o.module, title: `${o.label} on ${ecc.name}`, href: `/o/${sys}/${moduleSlug(o.module)}` }));
  if (objItems.length) groups.push({ kind: "object", label: "Objects", items: objItems });
  const actions: { id: string; title: string; href: string; kw: string }[] = [
    { id: "approvals", title: `Approvals waiting ${wf.workRecords({ status: "proposed", limit: 1 }).total.toLocaleString("en-US")}`, href: "/work?filter=approvals", kw: "approve approval approvals waiting" },
    { id: "export-fix-sheet", title: "Export fix sheet", href: "/work?export=1", kw: "export fix sheet" },
    { id: "extract", title: `Extract ${ecc.name}`, href: `/?open=system:${ecc.id}`, kw: "extract extraction system" },
  ];
  const actItems = actions.filter((a) => text.length >= 2 && text.split(/\s+/).every((t) => a.kw.includes(t))).map(({ id, title, href }) => ({ id, title, href }));
  if (actItems.length) groups.push({ kind: "action", label: "Actions", items: actItems });
  return { groups };
}

/** The landscape with the open work of Material master following the decisions made on the ledger. */
function withOpenDelta(l: Landscape): Landscape {
  const delta = wf.workOpenDelta();
  if (delta === 0) return l;
  return { ...l, cells: l.cells.map((c) => (c.module === "material_master" && c.open_work != null ? { ...c, open_work: c.open_work + delta } : c)) };
}

/** A write in fixture mode (POST, PUT, DELETE): applied to the in-memory work fixture. */
const fxWritebacks = [
  { id: "wb-1", finding_id: "f-1", version_id: null, requested_by: "u-ana", records_updated: 12, sap_host: "sap-ecc.example.com", created_at: "2026-07-31T08:00:00Z", check_id: "MM022", module: "material_master", rule_message: "Material group is blank.", requested_by_name: "Ana Roberts" },
  { id: "wb-2", finding_id: "f-2", version_id: null, requested_by: "u-me", records_updated: 4, sap_host: "sap-ecc.example.com", created_at: "2026-07-31T09:00:00Z", check_id: "MM031", module: "material_master", rule_message: "Base unit is blank.", requested_by_name: "Demo user" },
];
export function fixtureWrite<T>(method: string, path: string, body: unknown, params: Params): T {
  const mfa = mfaWrite(method, path, (body ?? {}) as Record<string, unknown>);
  if (mfa !== NONE_MFA) return mfa as T;
  const w5 = [ruleGateWrite(method, path, (body ?? {}) as Record<string, unknown>), attributesWrite(method, path, (body ?? {}) as Record<string, unknown>), recordContractsWrite(method, path, (body ?? {}) as Record<string, unknown>), rulePacksWrite(method, path, (body ?? {}) as Record<string, unknown>, params)]
    .find((x) => x !== NONE_RULE_GATE && x !== NONE_ATTRIBUTES && x !== NONE_RECORD_CONTRACTS && x !== NONE_RULE_PACKS);
  if (w5 !== undefined) return w5 as T;
  const w3 = [evidenceWrite(method, path), fieldUsageWrite(method, path, (body ?? {}) as Record<string, unknown>), blastWrite(method, path, (body ?? {}) as Record<string, unknown>), pruningWrite(method, path, (body ?? {}) as Record<string, unknown>), behaviourWrite(method, path)]
    .find((x) => x !== NONE_EVIDENCE && x !== NONE_FIELD_USAGE && x !== NONE_BLAST && x !== NONE_PRUNING && x !== NONE_BEHAVIOUR);
  if (w3 !== undefined) return w3 as T;
  const sdw = setupDWrite(method, path, body);
  if (sdw !== NONE_SETUP_D) return sdw as T;
  const recw = recordsWrite(method, path, body);
  if (recw !== NONE_RECORDS) return recw as T;
  const wbw = wbWrite(method, path, body);
  if (wbw !== NONE_WB) return wbw as T;
  const pfw = portfolioWrite(method, path, body);
  if (pfw !== NONE_PORTFOLIO) return pfw as T;
  const wbApprove = /^\/writeback\/approve\/([^/]+)$/.exec(path);
  if (method === "POST" && wbApprove) {
    // the API refuses with 409 and this detail while live write-back is off (api/routes/writeback.py approve_writeback)
    throw new Error("Live SAP write-back is off on this deployment. Deliver the fixes with the export.");
  }
  const wbReject = /^\/writeback\/reject\/([^/]+)$/.exec(path);
  if (method === "POST" && wbReject) return { id: wbReject[1], status: "rejected", reason: String((body as { reason?: string } | null)?.reason ?? "") } as T;
  const req = requestsWrite(method, path, body);
  if (req !== NONE_REQ) return req as T;
  const aw = insightsWrite(method, path, body);
  if (aw !== NONE_INSIGHTS_WRITE) return aw as T;
  const step10 = step10Write(method, path, body);
  if (step10 !== NONE_STEP10) return step10 as T;
  if (method === "POST" && (path === "/work/decide" || /^\/work\/groups\/[^/]+\/(accept-all|set-value)$/.test(path))) guardDecision();
  const xdb = externalDbWrite(method, path, body);
  if (xdb !== NONE_EXTERNAL_DB) return xdb as T;
  const step9 = step9Write(method, path, body);
  if (step9 !== NONE_STEP9) return step9 as T;
  const cfg = configWrite(method, path);
  if (cfg !== NONE_CONFIG) return cfg as T;
  const dw = designWrite(method, path);
  if (dw !== NONE_DESIGN) return dw as T;
  const cl = cleaningWrite(method, path, (body ?? {}) as Record<string, unknown>);
  if (cl !== NONE_CLEANING) return cl as T;
  const lgw = ledgerWrite(method, path, (body ?? {}) as Record<string, unknown>);
  if (lgw !== NONE_LEDGER) return lgw as T;
  const rplw = replayWrite(method, path, (body ?? {}) as Record<string, unknown>);
  if (rplw !== NONE_REPLAY) return rplw as T;
  const rprw = rulePrecisionWrite(method, path, (body ?? {}) as Record<string, unknown>);
  if (rprw !== NONE_RULE_PRECISION) return rprw as T;
  const w4 = [shadowWrite(method, path), readinessWrite(method, path, (body ?? {}) as Record<string, unknown>), cutoverWrite(method, path, (body ?? {}) as Record<string, unknown>), evidencePackWrite(method, path)]
    .filter((x) => x !== NONE_SHADOW && x !== NONE_READINESS && x !== NONE_CUTOVER && x !== NONE_EVIDENCE_PACK);
  if (w4.length) return w4[0] as T;
  const kfw = keyForecastWrite(method, path, (body ?? {}) as Record<string, unknown>);
  if (kfw !== NONE_KEY_FORECAST) return kfw as T;
  const nmw = normalisationWrite(method, path, (body ?? {}) as Record<string, unknown>);
  if (nmw !== NONE_NORMALISATION) return nmw as T;
  const sq = stewardQueueWrite(method, path, (body ?? {}) as Record<string, unknown>);
  if (sq !== NONE_STEWARDQ) return sq as T;
  const fnw = findingsWrite(method, path, (body ?? {}) as Record<string, unknown>);
  if (fnw !== NONE_FINDINGS) return fnw as T;
  const pd = discoveryWrite(method, path, body);
  if (pd !== NONE_DISCOVERY) return pd as T;
  const rpw = rulePromotionWrite(method, path, body);
  if (rpw !== NONE_RULE_PROMOTION) return rpw as T;
  const riw = ruleImpactWrite(method, path, body);
  if (riw !== NONE_RULE_IMPACT) return riw as T;
  const rvw = ruleVersionsWrite(method, path, body);
  if (rvw !== NONE_RULE_VERSIONS) return rvw as T;
  const fdw = fixDraftsWrite(method, path, body);
  if (fdw !== NONE_FIX_DRAFTS) return fdw as T;
  const dcw = dataRequestsWrite(method, path, body);
  if (dcw !== NONE_DATA_REQUESTS) return dcw as T;
  const svw = survivorshipWrite(method, path, body);
  if (svw !== NONE_SURVIVORSHIP) return svw as T;
  const svp = survivorshipPreviewWrite(method, path, body);
  if (svp !== NONE_SURVIVORSHIP_PREVIEW) return svp as T;
  const rdw = referenceDataWrite(method, path, body);
  if (rdw !== NONE_REFERENCE_DATA) return rdw as T;
  const ar = anomalyRulesWrite(method, path, body);
  if (ar !== NONE_ANOMALY_RULES) return ar as T;
  const lmw = learnedMonitorsWrite(method, path, body);
  if (lmw !== NONE_LEARNED_MONITORS) return lmw as T;
  const mn = miningWrite(method, path, body);
  if (mn !== NONE_MINING) return mn as T;
  const cw = compareWrite(method, path, body);
  if (cw !== NONE_COMPARE) return cw as T;
  const mg = migrationWrite(method, path, body);
  if (mg !== NONE_MIGRATION) return mg as T;
  const mr = matchWrite(method, path, body);
  if (mr !== NONE_MATCH) return mr as T;
  const iw = issuesWrite(method, path, body);
  if (iw !== NONE_ISSUES) return iw as T;
  const xw = exceptionsWrite(method, path, body);
  if (xw !== NONE_EXCEPTIONS) return xw as T;
  const tw = triageWrite(method, path, body);
  if (tw !== NONE_TRIAGE) return tw as T;
  const swq = stewardWrite(method, path, body);
  if (swq !== NONE_STEWARD) return swq as T;
  const acw = academyWrite(method, path, body);
  if (acw !== NONE_ACADEMY) return acw as T;
  const mw = maintenanceWrite(method, path, body);
  if (mw !== NONE_MAINTENANCE) return mw as T;
  const lw = llmWrite(method, path, body);
  if (lw !== NONE_LLM) return lw as T;
  const pw = profileWrite(method, path, body);
  if (pw !== NONE_PROFILE) return pw as T;
  const cnw = connectivityWrite(method, path, body);
  if (cnw !== NONE_CONNECTIVITY) return cnw as T;
  const stw = syncTriggerWrite(method, path, body);
  if (stw !== NONE_SYNC_TRIGGER) return stw as T;
  const sw = simulationsWrite(method, path, body);
  if (sw !== NONE_SIMULATIONS) return sw as T;
  const roles = rolesFixtureWrite(method, path, body, params);
  if (roles !== NONE_ROLES) return roles as T;
  const out = ((): unknown => {
    const s6 = sys6bWrite(method, path, body);
    if (s6 !== NOT_MINE) return s6;
    if (method === "POST" && path === "/work/decide") return wf.decideFixture(body as { items: never[] });
    const group = /^\/work\/groups\/([^/]+)\/(accept-all|set-value)$/.exec(path);
    if (method === "POST" && group) return group[2] === "accept-all" ? wf.acceptAllFixture(decodeURIComponent(group[1])) : wf.setValueFixture(decodeURIComponent(group[1]), body as { value: string });
    if (method === "POST" && path === "/actions/undo") return wf.undoFixture(body as { action_id: string });
    const batch = /^\/remediation\/batches\/([^/]+)\/(approve|send-back)$/.exec(path);
    if (method === "POST" && batch) return wf.batchFixture(batch[2] as "approve" | "send-back", decodeURIComponent(batch[1]), (body as { note?: string } | undefined)?.note, (body as { without_blank?: boolean } | undefined)?.without_blank === true);
    if (method === "POST" && path === "/remediation/batches/from-cleaning") return wf.draftBatchFixture((body as { name: string }).name, 24);
    if (method === "POST" && path === "/remediation/batches/from-simulation") return wf.draftBatchFixture((body as { name: string }).name, 18);
    const item = /^\/remediation\/batches\/([^/]+)\/items\/([^/]+)$/.exec(path);
    if (method === "PATCH" && item) return wf.patchBatchItemFixture(decodeURIComponent(item[1]), decodeURIComponent(item[2]), (body as { proposed_value: string | null }).proposed_value);
    const accept = /^\/remediation\/batches\/([^/]+)\/accept-high-confidence$/.exec(path);
    if (method === "POST" && accept) return wf.acceptHighConfidenceFixture(decodeURIComponent(accept[1]));
    const reassign = /^\/remediation\/batches\/([^/]+)\/reassign$/.exec(path);
    if (method === "POST" && reassign) return { batch_id: decodeURIComponent(reassign[1]), reassigned: 3, action_id: "fx-reassign" };
    const send = /^\/remediation\/batches\/([^/]+)\/export$/.exec(path);
    if (method === "POST" && send) return wf.sendBatchFixture(decodeURIComponent(send[1]));
    const rescore = /^\/remediation\/batches\/([^/]+)\/rescore$/.exec(path);
    if (method === "POST" && rescore) {
      return { batch_id: decodeURIComponent(rescore[1]), provisional: true, label: "provisional until next extract", modules: [
        { module: "material_master", run_id: "run-fx-1", before: 71.4, after: 73.2, delta: { score: 1.8 }, resolved: 14, still_failing: 2, rules_run: ["MM003", "MM_DISPO"] },
      ] };
    }
    const loaded = /^\/remediation\/batches\/([^/]+)\/loaded$/.exec(path);
    if (method === "POST" && loaded) return wf.loadedBatchFixture(decodeURIComponent(loaded[1]));
    const live = /^\/writeback\/batches\/([^/]+)\/(check|send)$/.exec(path);
    if (method === "POST" && live) return live[2] === "check" ? wf.writebackCheckFixture(decodeURIComponent(live[1])) : wf.writebackSendFixture(decodeURIComponent(live[1]));
    const runAct = /^\/writeback\/batches\/([^/]+)\/run\/(resume|cancel|retry-failed)$/.exec(path);
    if (method === "POST" && runAct) return wf.writebackRunAct(decodeURIComponent(runAct[1]), runAct[2] as "resume" | "cancel" | "retry-failed", body as { include_needs_check?: boolean } | undefined);
    const read = /^\/notifications\/([^/]+)\/read$/.exec(path);
    if (method === "PUT" && path === "/notifications/read-all") return ap.readAllFixture();
    if (method === "PUT" && read) return ap.readFixture(decodeURIComponent(read[1]));
    const remind = /^\/people\/([^/]+)\/remind$/.exec(path);
    if (method === "POST" && remind) return ap.remindFixture(decodeURIComponent(remind[1]));
    if (method === "PUT" && path === "/triage/sla-policies") return ap.putPolicyFixture(body as never);
    const sla = /^\/triage\/sla-policies\/([^/]+)$/.exec(path);
    if (method === "DELETE" && sla) return ap.deletePolicyFixture(decodeURIComponent(sla[1]));
    if (method === "PUT" && path === "/triage/settings") return ap.putSettingsFixture(body as never);
    if (method === "PUT" && path === "/views") return wf.putViewFixture(body as never);
    const delView = /^\/views\/([^/]+)$/.exec(path);
    if (method === "DELETE" && delView) return wf.deleteViewFixture(decodeURIComponent(delView[1]));
    const mdm = mdmFixtureWrite(method, path, body);
    if (mdm !== undefined) return mdm;
    const ent = enterpriseFixtureWrite(method, path, body);
    if (ent !== NONE_ENTERPRISE) return ent;
    const dqw = dqFirewallWrite(method, path, body);
    if (dqw !== NONE_DQ_FIREWALL) return dqw;
    const sbw = subjectWrite(method, path, body);
    if (sbw !== NONE_SUBJECT) return sbw;
    const acw = academyAdminWrite(method, path, body);
    if (acw !== NONE_ACADEMY_ADMIN) return acw;
    const admin = adminFixtureWrite(method, path, body, params);
    if (admin !== NONE_ADMIN) return admin;
    void params;
    throw new FixtureNotFound(`${method} ${path}`);
  })();
  return out as T;
}

export { resetAdminFixture } from "./admin";
export { resetEnterpriseFixture } from "./enterprise";

/** A file in fixture mode: the step 9 certificate PDF, the enterprise stand-ins, then the admin area's. */
export function fixtureDownload(path: string, params: Record<string, unknown>, fallback: string): { name: string; text: string } {
  return cutoverDownload(path) ?? evidencePackDownload(path) ?? replayDownload(path) ?? keyForecastDownload(path) ?? requestsDownload(path) ?? configDownload(path) ?? discoveryDownload(path) ?? step9Download(path) ?? enterpriseFixtureDownload(path) ?? adminFixtureDownload(path, params, fallback);
}
export const fixtureExport = wf.exportFixture;
export const fixtureImport = wf.importFixture;
export const resetWorkFixture = (): void => {
  wf.resetWorkFixture();
  ap.resetApprovalsFixture();
  resetSys6b();
  resetRolesFixture();
  resetStep9Fixture();
  resetStep10Fixture();
  resetRequestsFixture();
  resetIssuesFixture();
  resetExceptionsFixture();
  resetTriageFixture();
  resetStewardFixture();
  resetMaintenanceFixture();
  resetAcademyFixture();
  resetLlmFixture();
  resetProfileFixture();
  resetSyncTriggerFixture();
  resetConnectivityFixture();
  resetSimulationsFixture();
  resetCleaningFixture();
  resetStewardQueueFixture();
  resetLedgerFixture();
  resetReplayFixture();
  resetRulePrecisionFixture();
  resetKeyForecastFixture();
  resetShadowFixture();
  resetReadinessFixture();
  resetCutoverFixture();
  resetEvidencePackFixture();
  resetMfaFixture();
  resetRuleGateFixture();
  resetAttributesFixture();
  resetRecordContractsFixture();
  resetRulePacksFixture();
  resetNormalisationFixture();
  resetFindingsFixture();
  resetDiscoveryFixture();
  resetEvidenceFixture();
  resetFieldUsageFixture();
  resetBlastFixture();
  resetPruningFixture();
};
export { resetStep9Fixture, resetStep10Fixture };

/** The answer to one v2 read in fixture mode. Throws a 404-shaped error for a path the contract does not have. */
/** The fixture rules' lineage graphs and blast radii, exported from the real lineage model (sap/lineage_model.yaml). */
function lineageRead(path: string, params: Params): unknown {
  const lin = lineageJson as { graph: Record<string, unknown>; blast: Record<string, unknown> };
  if (path === "/lineage/graph") {
    const id = String(params.node ?? "").replace(/^check:/, "");
    if (!lin.graph[id]) throw new FixtureNotFound(path);
    return lin.graph[id];
  }
  const rr = /^\/lineage\/rule\/([^/]+)$/.exec(path);
  if (rr) {
    const id = decodeURIComponent(rr[1]);
    const g = lin.graph[id] as { nodes: { type: string; label: string }[] } | undefined;
    if (!g) throw new FixtureNotFound(path);
    const fields = g.nodes.filter((n) => n.type === "field").map((n) => n.label);
    const tables = g.nodes.filter((n) => n.type === "table").map((n) => n.label);
    return { check_id: id, module: "material_master", fields, targets: [], tables, joins: tables.length > 1 ? [{ parent: tables[0], child: tables[1], on: [["MATNR", "MATNR"]], cardinality: "1:N" }] : [], glossary_terms: [], owners: [] };
  }
  const guards = guardsJson as { model: unknown; guards: Record<string, unknown> };
  if (path === "/lineage/model") return guards.model;
  if (path === "/lineage/guards") {
    const g = guards.guards[String(params.node ?? "")];
    if (!g) throw new FixtureNotFound(path);
    return { ...(g as object), version_id: null };
  }
  const imp = /^\/lineage\/impact\/([^/]+)$/.exec(path);
  if (imp) {
    type N = { id: string; label: string };
    const m = guards.model as { model_version: number; kpis: N[]; processes: N[]; features: N[] };
    const row = (n: N, type: string, findings: number, records: number, sev: string, impact: string | null, hops: number, cost: number) => ({ ...n, type, findings, check_ids: [`FX-${n.id.slice(-4)}`], records_affected: records, max_records: records, worst_severity: sev, worst_impact: impact, min_hops: hops, cost_at_risk: cost });
    return {
      version_id: decodeURIComponent(imp[1]), model_version: m.model_version, cost_available: true,
      kpis: m.kpis.slice(0, 2).map((n, i) => row(n, "kpi", 3 - i, 420 - i * 150, i ? "medium" : "critical", null, 3, 180000 - i * 60000)),
      processes: m.processes.filter((n) => !n.id.includes("-")).slice(0, 2).map((n, i) => row(n, "process", 2 + i, 310 - i * 90, i ? "high" : "critical", null, 2, 95000 - i * 30000)),
      features: m.features.slice(0, 2).map((n, i) => row(n, "feature", 1 + i, 260 - i * 100, "high", i ? "degraded" : "full_block", 1, 70000 - i * 25000)),
      unmapped_checks: ["FX-ORPHAN-1"],
    };
  }
  const blast = /^\/lineage\/blast-radius\/([^/]+)\/([^/]+)$/.exec(path);
  if (blast) {
    const b = lin.blast[decodeURIComponent(blast[2])];
    if (!b) throw new FixtureNotFound(path);
    return { version_id: decodeURIComponent(blast[1]), ...b };
  }
  return undefined;
}

/** A deterministic forecast per module: twelve daily scores three days apart, ending at the landscape score. */
function forecastRead(path: string): unknown {
  const m = /^\/analytics\/forecast\/([^/]+)$/.exec(path);
  if (!m) return undefined;
  const mod = decodeURIComponent(m[1]);
  const cell = landscapeFixture.cells.find((c) => c.module === mod && c.score != null);
  if (!cell) return { module_id: mod, forecast: null, message: "Need at least 3 data points for forecasting (have 0)" };
  const seed = [...mod].reduce((s, ch) => s + ch.charCodeAt(0), 0);
  const end = cell.score as number;
  // slope between -0.1 and +0.5 points a day; a module far below 95 climbs faster
  const slope = Math.round((Math.min(0.5, (95 - end) / 60) - (seed % 3) * 0.05) * 100) / 100;
  const history = Array.from({ length: 12 }, (_, i) => {
    const day = (i - 11) * 3;
    const wobble = ((seed * (i + 3)) % 7) / 7 - 0.5;
    return { day, score: Math.round(Math.min(100, end + slope * day + (i === 11 ? 0 : wobble)) * 10) / 10 };
  });
  const n = history.length;
  const mx = history.reduce((s, p) => s + p.day, 0) / n;
  const my = history.reduce((s, p) => s + p.score, 0) / n;
  const sxx = history.reduce((s, p) => s + (p.day - mx) ** 2, 0);
  const b = history.reduce((s, p) => s + (p.day - mx) * (p.score - my), 0) / sxx;
  const a = my - b * mx;
  const se = Math.sqrt(history.reduce((s, p) => s + (p.score - a - b * p.day) ** 2, 0) / (n - 2));
  const r1 = (v: number) => Math.round(Math.min(100, Math.max(0, v)) * 10) / 10;
  const at = (h: number) => {
    const pt = a + b * h;
    const half = 2.23 * se * Math.sqrt(1 + 1 / n + (h - mx) ** 2 / sxx);
    return { [`forecast_${h}d`]: r1(pt), [`forecast_${h}d_low`]: r1(pt - half), [`forecast_${h}d_high`]: r1(pt + half) };
  };
  const h7 = at(7);
  return {
    module_id: mod,
    forecast: {
      module_id: mod,
      current_score: end,
      ...h7,
      ...at(30),
      ...at(90),
      trend: b > 0.1 ? "improving" : b < -0.3 ? "critical" : b < -0.1 ? "declining" : "stable",
      confidence: r1(100 - ((h7.forecast_7d_high as number) - (h7.forecast_7d_low as number))),
      points: n,
      span_days: 33,
      history,
      contributing_factors: [],
    },
  };
}

// The static fixtures were written as if today were FIXTURE_TODAY. Every read moves their dates by whole days
// so the demo always looks current: last run yesterday, due dates ahead, history behind.
// ponytail: readers already built on Date.now() are marked live and left alone; a reader that mixes both
// keeps its literals as written. Move such a reader's literals to Date.now() offsets if they start to look stale.
export const FIXTURE_TODAY = "2026-08-04";
const DAY = 86_400_000;
const liveOut = new WeakSet<object>();
const live = <V,>(v: V): V => { if (v && typeof v === "object") liveOut.add(v as object); return v; };
const ISO_DATE = /^(20[2-9]\d)-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$/;

export function fixtureDayShift(now = Date.now()): number {
  return Math.floor((now - Date.parse(`${FIXTURE_TODAY}T00:00:00Z`)) / DAY);
}

export function shiftFixtureDates<V>(v: V, days: number): V {
  if (days === 0) return v;
  if (typeof v === "string") {
    const m = ISO_DATE.exec(v);
    if (!m || Number(m[1]) < 2026) return v;
    const at = new Date(Date.parse(m[2] ? v : `${v}T00:00:00Z`) + days * DAY).toISOString();
    return (m[2] ? at : at.slice(0, 10)) as V;
  }
  if (Array.isArray(v)) return v.map((x) => shiftFixtureDates(x, days)) as V;
  if (v && typeof v === "object" && Object.getPrototypeOf(v) === Object.prototype) {
    return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, shiftFixtureDates(x, days)])) as V;
  }
  return v;
}

export function fixtureResponse<T>(path: string, params: Params): T {
  const out = fixtureResponseRaw<T>(path, params);
  return out && typeof out === "object" && liveOut.has(out as object) ? out : shiftFixtureDates(out, fixtureDayShift());
}

function fixtureResponseRaw<T>(path: string, params: Params): T {
  const mfa = mfaRead(path);
  if (mfa !== NONE_MFA) return live(mfa) as T;
  const w5r = [ruleGateRead(path, params), attributesRead(path, params), recordContractsRead(path, params), rulePacksRead(path, params)]
    .find((x) => x !== NONE_RULE_GATE && x !== NONE_ATTRIBUTES && x !== NONE_RECORD_CONTRACTS && x !== NONE_RULE_PACKS);
  if (w5r !== undefined) return live(w5r) as T;
  const r3 = [evidenceRead(path), fieldUsageRead(path, params), blastRead(path, params), pruningRead(path, params), behaviourRead(path), exposureRead(path)]
    .find((x) => x !== NONE_EVIDENCE && x !== NONE_FIELD_USAGE && x !== NONE_BLAST && x !== NONE_PRUNING && x !== NONE_BEHAVIOUR && x !== NONE_EXPOSURE);
  if (r3 !== undefined) return live(r3) as T;
  const sd = setupDRead(path, params);
  if (sd !== NONE_SETUP_D) return sd as T;
  const ext = extensionsRead(path, params);
  if (ext !== NONE_EXTENSIONS) return ext as T;
  const rec = recordsRead(path, params);
  if (rec !== NONE_RECORDS) return rec as T;
  const wbq = wbRead(path, params);
  if (wbq !== NONE_WB) return wbq as T;
  const pfr = portfolioRead(path, params);
  if (pfr !== NONE_PORTFOLIO) return pfr as T;
  const wbr = wf.writebackRunRead(path, params as Record<string, string | number | boolean>);
  if (wbr !== undefined) return wbr as T;
  const ms = migrationScenariosRead(path, params);
  if (ms !== NONE_MIGRATION_SCENARIOS) return ms as T;
  const req = requestsRead(path, params);
  if (req !== NONE_REQ) return req as T;
  const step10 = step10Read(path, params);
  if (step10 !== NONE_STEP10) return step10 as T;
  const xdb = externalDbRead(path);
  if (xdb !== NONE_EXTERNAL_DB) return xdb as T;
  const mv = moveRead(path);
  if (mv !== NONE_MOVE) return mv as T;
  const step9 = step9Read(path, params);
  if (step9 !== NONE_STEP9) return step9 as T;
  const lin = lineageRead(path, params);
  if (lin !== undefined) return lin as T;
  const fc = forecastRead(path);
  if (fc !== undefined) return fc as T;
  const cfg = configRead(path);
  if (cfg !== NONE_CONFIG) return cfg as T;
  const cfm = configMatchRead(path, params);
  if (cfm !== NONE_CONFIG) return cfm as T;
  const cl = cleaningRead(path, params);
  if (cl !== NONE_CLEANING) return live(cl) as T;
  const lg = ledgerRead(path, params);
  if (lg !== NONE_LEDGER) return lg as T;
  const rpl = replayRead(path, params);
  if (rpl !== NONE_REPLAY) return live(rpl) as T;
  const rp = rulePrecisionRead(path, params);
  if (rp !== NONE_RULE_PRECISION) return live(rp) as T;
  const w4r = [shadowRead(path, params), readinessRead(path, params), cutoverRead(path), evidencePackRead(path, params)]
    .find((x) => x !== NONE_SHADOW && x !== NONE_READINESS && x !== NONE_CUTOVER && x !== NONE_EVIDENCE_PACK);
  if (w4r !== undefined) return live(w4r) as T;
  const kf = keyForecastRead(path, params);
  if (kf !== NONE_KEY_FORECAST) return live(kf) as T;
  const nm = normalisationRead(path, params);
  if (nm !== NONE_NORMALISATION) return live(nm) as T;
  const sq = stewardQueueRead(path, params);
  if (sq !== NONE_STEWARDQ) return live(sq) as T;
  const fnr = findingsRead(path, params);
  if (fnr !== NONE_FINDINGS) return live(fnr) as T;
  const pd = discoveryRead(path, params);
  if (pd !== NONE_DISCOVERY) return live(pd) as T;
  const rpr = rulePromotionRead(path, params);
  if (rpr !== NONE_RULE_PROMOTION) return rpr as T;
  const rvr = ruleVersionsRead(path);
  if (rvr !== NONE_RULE_VERSIONS) return rvr as T;
  const fdr = fixDraftsRead(path);
  if (fdr !== NONE_FIX_DRAFTS) return fdr as T;
  const dcr = dataRequestsRead(path);
  if (dcr !== NONE_DATA_REQUESTS) return dcr as T;
  const sv = survivorshipRead(path);
  if (sv !== NONE_SURVIVORSHIP) return sv as T;
  const rdr = referenceDataRead(path, params);
  if (rdr !== NONE_REFERENCE_DATA) return rdr as T;
  const lsr = loadSimulationRead(path);
  if (lsr !== NONE_LOAD_SIMULATION) return lsr as T;
  const lpr = loadPlanRead(path, params);
  if (lpr !== NONE_LOAD_PLAN) return lpr as T;
  const par = processAnalyticsRead(path, params);
  if (par !== NONE_PROCESS_ANALYTICS) return par as T;
  const flr = fieldLineageRead(path, params);
  if (flr !== NONE_FIELD_LINEAGE) return flr as T;
  const ars = anomalyRulesRead(path);
  if (ars !== NONE_ANOMALY_RULES) return ars as T;
  const lmr = learnedMonitorsRead(path);
  if (lmr !== NONE_LEARNED_MONITORS) return lmr as T;
  const mn = miningRead(path);
  if (mn !== NONE_MINING) return mn as T;
  const mh = mdmHealthRead(path);
  if (mh !== NONE_MDM_HEALTH) return mh as T;
  const wa = workAnalyticsRead(path, params);
  if (wa !== NONE_WORK_ANALYTICS) return wa as T;
  const cr = compareRead(path, params);
  if (cr !== NONE_COMPARE) return cr as T;
  const mg = migrationRead(path, params);
  if (mg !== NONE_MIGRATION) return mg as T;
  const ins = insightsRead(path, params);
  if (ins !== NONE_INSIGHTS) return ins as T;
  const an = analyticsRead(path);
  if (an !== NONE_ANALYTICS) return an as T;
  const s4 = s4Read(path);
  if (s4 !== NONE_S4) return s4 as T;
  const sc = scoreRead(path);
  if (sc !== NONE_SCORE) return sc as T;
  const ds = designRead(path, params);
  if (ds !== NONE_DESIGN) return ds as T;
  const dp = depthRead(path, params);
  if (dp !== NONE_DEPTH) return dp as T;
  const lk = linksRead(path, params);
  if (lk !== NONE_LINKS) return lk as T;
  const ctg = catalogueRead(path, params);
  if (ctg !== NONE_CATALOGUE) return ctg as T;
  const iss = issuesRead(path, params);
  if (iss !== NONE_ISSUES) return iss as T;
  const exc = exceptionsRead(path, params);
  if (exc !== NONE_EXCEPTIONS) return live(exc) as T;
  const tri = triageRead(path, params);
  if (tri !== NONE_TRIAGE) return live(tri) as T;
  const stw = stewardRead(path, params);
  if (stw !== NONE_STEWARD) return live(stw) as T;
  const aut = automationRead(path);
  if (aut !== NONE_AUTOMATION) return live(aut) as T;
  const acd = academyRead(path);
  if (acd !== NONE_ACADEMY) return live(acd) as T;
  const mnt = maintenanceRead(path);
  if (mnt !== NONE_MAINTENANCE) return live(mnt) as T;
  const llm = llmRead(path);
  if (llm !== NONE_LLM) return llm as T;
  const pf = profileRead(path, params);
  if (pf !== NONE_PROFILE) return pf as T;
  const scf = sourceConfigRead(path, params);
  if (scf !== NONE_SOURCE_CONFIG) return scf as T;
  const cn = connectivityRead(path);
  if (cn !== NONE_CONNECTIVITY) return live(cn) as T;
  const str = syncTriggerRead(path);
  if (str !== NONE_SYNC_TRIGGER) return live(str) as T;
  const sim = simulationsRead(path);
  if (sim !== NONE_SIMULATIONS) return sim as T;
  const att = attentionRead(path, params);
  if (att !== NONE_ATTENTION) return att as T;
  const mat = materialsRead(path);
  if (mat !== NONE_MATERIALS) return mat as T;
  const mr = matchRead(path);
  if (mr !== NONE_MATCH) return mr as T;
  const rolesStep = rolesFixtureResponse(path, params);
  if (rolesStep !== NONE_ROLES) return rolesStep as T;
  const ent = enterpriseFixtureResponse(path);
  if (ent !== NONE_ENTERPRISE) return live(ent) as T;
  const b8 = b8Read(path, params);
  if (b8 !== NONE_B8) return b8 as T;
  const dqr = dqFirewallRead(path);
  if (dqr !== NONE_DQ_FIREWALL) return dqr as T;
  const sbr = subjectRead(path);
  if (sbr !== NONE_SUBJECT) return sbr as T;
  const acr = academyAdminRead(path, params);
  if (acr !== NONE_ACADEMY_ADMIN) return live(acr) as T;
  const adminStep = adminFixtureResponse(path, params);
  if (adminStep !== NONE_ADMIN) return live(adminStep) as T;
  const s6 = sys6bRead(path, params);
  if (s6 !== NOT_MINE) return live(s6) as T;
  const runsStep = runsFixtureResponse(path, params);
  if (runsStep !== NONE) return live(runsStep) as T;
  // `?landscape=empty`: a tenant on its first day, with no system connected and nothing uploaded (the guided start).
  if (fixtureParam("landscape") === "empty") {
    if (path === "/landscape") return { ...landscapeFixture, systems: [], objects: [], cells: [], counts: { go: 0, at_risk: 0, no_go: 0 }, status_strip: { ...landscapeFixture.status_strip, run_at: null, records_checked: null, rules_measured: null } } as T;
    if (path === "/work/summary") return { ...(wf.workSummary(params) as object), objects: [] } as T;
    if (path === "/status") return { ...landscapeFixture.status_strip, run_at: null, records_checked: null, rules_measured: null, scored_in_s: null } as T;
    if (path === "/shell/counts") return { fix: 0, inbox: ap.unreadFixture().count } as T;
  }
  const out = ((): unknown => {
    if (path === "/landscape") return withPolicyMarks(withContractMarks(withSystems(withOpenDelta(withSuccessFactors(landscapeFixture)))));
    if (path === "/status") return withSandbox(landscapeFixture.status_strip as StatusStrip);
    const receipt = /^\/objects\/([^/]+)\/receipt$/.exec(path);
    if (receipt) {
      const r = receipts[decodeURIComponent(receipt[1])];
      if (!r) throw new FixtureNotFound(path);
      return { ...r, contract_breaches: receiptContractBreaches(r.module), ...receiptPolicy(r.module) };
    }
    if (path === "/command") return command(String(params.q ?? ""));
    if (path === "/versions") return { ...runs, versions: runs.versions.slice(0, Number(params.limit ?? 8)) };
    if (path === "/work/records") return wf.workRecords(params);
    if (path === "/work/summary") return wf.workSummary(params);
    if (path === "/work/groups") return wf.workGroups(params);
    const detail = /^\/work\/records\/([^/]+)\/(.+)$/.exec(path);
    if (detail) return wf.workRecord(decodeURIComponent(detail[1]), decodeURIComponent(detail[2]));
    const links = /^\/records\/([^/]+)\/(.+)\/links$/.exec(path);
    if (links) return wf.recordLinks(decodeURIComponent(links[1]), decodeURIComponent(links[2]));
    if (path === "/views") return wf.views(String(params.route ?? "work"));
    if (path === "/shell/counts") return { fix: work.total + wf.workOpenDelta(), inbox: ap.unreadFixture().count };
    if (path === "/remediation/batches") return wf.batchesFixture();
    if (path === "/remediation/monitor") return wf.monitorFixture();
    if (path === "/work/back-after-clean") return wf.backAfterCleanFixture();
    const events = /^\/remediation\/batches\/([^/]+)\/events$/.exec(path);
    if (events) return wf.batchEventsFixture(decodeURIComponent(events[1]));
    const diff = /^\/remediation\/batches\/([^/]+)\/diff$/.exec(path);
    if (diff) return wf.batchDiffFixture(decodeURIComponent(diff[1]));
    const pkgs = /^\/remediation\/batches\/([^/]+)\/packages$/.exec(path);
    if (pkgs) return wf.batchPackagesFixture(decodeURIComponent(pkgs[1]));
    if (/^\/remediation\/batches\/[^/]+\/propagation$/.test(path)) {
      return { count: 3, extensions: 2, duplicates: 1, items: [
        { parent_item_id: "bi-1", record_key: "MATNR=000000000010006120|WERKS=2000", check_id: "MM_DISPO", field: "MARC.DISPO", proposed_value: "001", via: "extension" },
        { parent_item_id: "bi-1", record_key: "MATNR=000000000010006120|WERKS=3000", check_id: "MM_DISPO", field: "MARC.DISPO", proposed_value: "001", via: "extension" },
        { parent_item_id: "bi-2", record_key: "MATNR=000000000010006121", check_id: "MM003", field: "MARA.MTART", proposed_value: "FERT", via: "duplicate" },
      ] };
    }
    const batchOne = /^\/remediation\/batches\/([^/]+)$/.exec(path);
    if (batchOne) return wf.batchFixtureDetail(decodeURIComponent(batchOne[1]));
    if (path === "/writeback/approvals") return { approvals: fxWritebacks, live_enabled: false };
    if (path === "/people") return ap.peopleFixture();
    if (path === "/people/next") return ap.nextFixture();
    const steward = /^\/analytics\/operational\/team\/([^/]+)$/.exec(path);
    if (steward) return ap.stewardFixture(decodeURIComponent(steward[1]));
    if (path === "/notifications") return ap.notificationsFixture(Number(params.limit ?? 50));
    if (path === "/notifications/unread-count") return ap.unreadFixture();
    if (path === "/triage/sla-policies") return ap.policiesFixture();
    if (path === "/triage/settings") return ap.settingsFixture();
    if (path === "/users/assignable") return ap.assignableFixture();
    if (path === "/findings") {
      const rows = Number(params.rows ?? 0);
      if (rows > 0) return { rules: syntheticRules(Math.min(rows, 200000)) };
      const mod = String(params.module ?? "");
      return { rules: mod === "material_master" ? baseRules : failingRulesOf(mod) };
    }
    const failing = /^\/findings\/rules\/([^/]+)\/records$/.exec(path);
    if (failing) return fixtureFailingRecords(String(params.version_id ?? ""), decodeURIComponent(failing[1]), Number(params.limit ?? RECORDS_PAGE), Number(params.offset ?? 0));
    const more = objectFixture(path, params);
    if (more !== undefined) return more;
    const mdm = mdmFixture(path, params);
    if (mdm !== undefined) return mdm;
    throw new FixtureNotFound(path);
  })();
  return out as T;
}
