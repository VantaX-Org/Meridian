/** Shadow load fixtures, shaped like api/routes/shadow_load.py. Uploading a log and comparing add a log and a match. Keys and codes only, never a name. */
import type { LearnedRule, LoadLog, LogPreview, Match, PredictorStat, Shadow, ShadowGroup, ShadowRecord } from "../shadow-load";

export const NONE_SHADOW = Symbol("not a shadow load path");

const ago = (d: number) => new Date(Date.now() - d * 86_400_000).toISOString();
const RUN = "mig-0002";
const notFound = () => Object.assign(new Error("not_found"), { status: 404, response: { status: 404, data: { detail: "not_found" } } });

const GROUPS: ShadowGroup[] = [
  { module: "material_master", predictor: "SL-CT", family: "check_table", words: "Base unit is not in the target's units of measurement", target_table: "MARA", target_field: "MEINS", field_text: "Base Unit of Measure", org_unit: "(client)", severity: "critical", basis: "live", provisional: false, records: 96, expected_message: { class: "M3", number: "021", text: "Unit of measure STK is not defined", support: 0.92 }, measured_precision: 0.94, samples: ["000000000010007001", "000000000010007002"] },
  { module: "material_master", predictor: "SL-NR", family: "number_range", words: "Material number lies outside every number range of the material type", target_table: "MARA", target_field: "MATNR", field_text: "Material Number", org_unit: "(client)", severity: "high", basis: "live", provisional: false, records: 212, expected_message: null, measured_precision: null, samples: ["000000000090000001"] },
  { module: "business_partner", predictor: "SL-CT", family: "check_table", words: "Country is not in the target's countries", target_table: "ADRC", target_field: "COUNTRY", field_text: "Country Key", org_unit: "(client)", severity: "medium", basis: "baseline", provisional: true, records: 1_327, expected_message: null, measured_precision: null, samples: ["0000100871", "0000100872"] },
  { module: "material_master", predictor: "SL-LRN", family: "learned", words: "Plant 2100 has been refused before with this value", target_table: "MARC", target_field: "WERKS", field_text: "Plant", org_unit: "2100", severity: "high", basis: "learned", provisional: true, records: 40, expected_message: { class: "M3", number: "190", text: null, support: 0.6 }, measured_precision: 0.41, samples: ["000000000010008001"] },
];
const SHADOW: Shadow = { run_id: RUN, config_basis: "live", records: 48_210, predicted_fail: 308, predicted_provisional: 1_367, not_evaluated: [{ predictor: "SL-FS-GRP", reason: "table_not_read", table: "T004G" }], match: null, created_at: ago(1) };
const MATCH: Match = {
  id: "sm-1", stage: "mock1", scope_records: 42_139, tp: 270, fp: 38, fn: 90, tn: 41_741, match_rate: 0.997, precision: 0.877, recall: 0.75, successes: "inferred",
  by_predictor: [{ predictor: "SL-CT", predicted: 200, confirmed: 190, precision: 0.95 }, { predictor: "SL-NR", predicted: 108, confirmed: 80, precision: 0.7407 }],
  by_message: [{ msg_class: "M3", msg_no: "021", text: "Unit of measure STK is not defined", records: 190, predicted: 190, top_predictor: "SL-CT" }, { msg_class: "M3", msg_no: "305", text: "Plant is not maintained", records: 90, predicted: 0, top_predictor: null }],
  unpredicted: [{ msg_class: "M3", msg_no: "305", text: "Plant is not maintained", records: 90, samples: ["000000000010008101", "000000000010008102"] }],
  unresolved_keys: 0, held_back_predicted: 12, learned: { message_maps: 3, rules_added: 1, rules_withdrawn: 0 }, created_at: ago(0),
};
const seedLogs = (): LoadLog[] => [];
const seedLearned = (): LearnedRule[] => [
  { id: "lr-1", target_table: "MARC", target_field: "WERKS", field_text: "Plant", value: "2100", msg_class: "M3", msg_no: "305", msg_text: "Plant is not maintained", support: 90, contradicted: 0, status: "active", updated_at: ago(0) },
  { id: "lr-2", target_table: "KNA1", target_field: "KTOKD", field_text: "Customer Account Group", value: null, msg_class: "M3", msg_no: "190", msg_text: null, support: 12, contradicted: 0, status: "active", updated_at: ago(2) },
];
const PREDICTORS: PredictorStat[] = [
  { id: "SL-CT", family: "check_table", words: "Value not in a check table", severity: "critical", scope: "all objects", predicted: 296, confirmed: 190, precision: 0.64, provisional: false },
  { id: "SL-LRN", family: "learned", words: "Value refused in an earlier load", severity: "high", scope: "learned", predicted: 60, confirmed: 25, precision: 0.41, provisional: true },
];
let logs = seedLogs();
let matched = false;
let learned = seedLearned();
export const resetShadowFixture = () => { logs = seedLogs(); matched = false; learned = seedLearned(); };

export function shadowRead(path: string, params: Record<string, unknown> = {}): unknown {
  const m = /^\/migration\/runs\/([^/]+)\/(shadow|shadow\/groups|shadow\/records|load-logs|shadow\/matches)$/.exec(path);
  if (m) {
    const id = decodeURIComponent(m[1]);
    if (id !== RUN) { if (m[2] === "load-logs") return { items: [] }; throw notFound(); }
    if (m[2] === "shadow") return { ...SHADOW, match: matched ? MATCH : null };
    if (m[2] === "shadow/groups") return { items: GROUPS.filter((g) => (!params.module || g.module === params.module) && (!params.predictor || g.predictor === params.predictor)) };
    if (m[2] === "shadow/records") {
      const items: ShadowRecord[] = ["000000000010007001", "000000000010007002", "000000000010007003"].map((k) => ({ record_key: k, source_table: "MARA", target_table: "MARA", target_field: String(params.target_field ?? "MEINS"), org_unit: "(client)", severity: "critical", basis: "live" }));
      return { items, next: null };
    }
    if (m[2] === "load-logs") return { items: logs };
    return { items: matched ? [MATCH] : [] };
  }
  if (path === "/migration/shadow/predictors") return { items: PREDICTORS };
  if (path === "/migration/shadow/learned") return { items: learned.filter((l) => !params.status || l.status === params.status) };
  return NONE_SHADOW;
}

export function shadowWrite(method: string, path: string): unknown {
  if (method === "POST" && path === "/migration/load-logs/preview") {
    const p: LogPreview = { headers: ["Material", "Type", "Msg class", "Msg no", "Message"], sample_rows: [{ Material: "10007001", Type: "E", "Msg class": "M3", "Msg no": "021", Message: "Unit of measure STK is not defined" }, { Material: "10008101", Type: "E", "Msg class": "M3", "Msg no": "305", Message: "Plant is not maintained" }], suggested_map: { key: ["Material"], msg_type: "Type", msg_class: "Msg class", msg_no: "Msg no", msg_text: "Message" }, remembered: true };
    return p;
  }
  if (method === "POST" && /^\/migration\/runs\/[^/]+\/load-logs$/.test(path)) {
    logs = [{ id: `ll-${logs.length + 1}`, source: "upload", filename: "mock1_log.csv", status: "parsed", stage: "mock1", lines: 42_139, records: 42_139, failed_records: 360, unresolved_keys: 0, target_table: "MARA", export_id: "exp-0001", error_detail: null, created_by_label: "Load lead", created_at: ago(0) }, ...logs];
    matched = true;
    return { id: logs[0].id, job_id: "job-ll" };
  }
  if (method === "POST" && /\/shadow\/compare$/.test(path)) { matched = true; return { job_id: "job-cmp" }; }
  const del = /^\/migration\/load-logs\/([^/]+)$/.exec(path);
  if (method === "DELETE" && del) { logs = logs.filter((l) => l.id !== decodeURIComponent(del[1])); matched = logs.length > 0 && matched; return undefined; }
  const dis = /^\/migration\/shadow\/learned\/([^/]+)\/dismiss$/.exec(path);
  if (method === "POST" && dis) {
    const r = learned.find((l) => l.id === decodeURIComponent(dis[1]));
    if (!r) throw notFound();
    r.status = "dismissed";
    return r;
  }
  return NONE_SHADOW;
}
