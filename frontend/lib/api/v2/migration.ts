/**
 * Migration analysis client (api/routes/migration.py): how ready the source data is to load into the target system.
 *
 *   POST   /migration/analyze                   (queue an analysis: source to source, source to target, or S/4 dry run)
 *   GET    /migration/runs                      (the analyses, newest first)
 *   GET    /migration/runs/{id}                 (one analysis with its gaps grouped by object, kind and severity)
 *   GET    /migration/runs/{id}/records         (records that will or will not load, with the reasons)
 *   GET    /migration/runs/{id}/findings        (the field-level gaps, filtered and paged)
 *   GET    /migration/runs/{id}/staging/paths   (the three staging paths for the run's target, the default first)
 *   GET    /migration/runs/{id}/staging         (dry run of the staging load: checks per table, nothing written)
 *   POST   /migration/runs/{id}/staging/load    (test run into the target's Migration Cockpit staging tables; the real
 *                                                load goes through the load family: POST /runs/{id}/load/staging/load, a job)
 *   POST   /migration/runs/{id}/staging/target-rules, /staging/template, /staging/filled, /staging/filled/load, /staging/reconcile
 *   POST   /migration/runs/{id}/staging/template/cockpit-file (the approved workbook as the Cockpit's own template file)
 *   GET|PUT|DELETE /systems/{id}/staging-database (the target's remote SAP HANA staging schema, never the password)
 *   GET    /migration/runs/{id}/staging/reconcile  (the last staging reconciliation kept on the run)
 *   POST   /sap-loads/staging/{id}/undo         (draft undo batch; refused with reasons when nothing can be undone)
 *   POST   /migration/runs/{id}/reconcile       (queue the post-load reconciliation against the target system)
 *   GET    /migration/runs/{id}/reconciliation  (its latest result: counts per table, three scores, stale flag)
 *   GET    /migration/runs/{id}/reconciliation/records  (missing, differing and unexpected records, paged)
 *   GET    /migration/runs/{id}/reconciliation/export   (the result as Excel)
 *   POST   /migration/runs/{id}/extract-target  (extract and analyse the run's objects from its target system, 409 if one is running)
 *   DELETE /migration/runs/{id}                 (the run with its gaps, load files, reconciliations and stored copies; 409 while it runs)
 *   GET    /migration/runs/{id}/findings/export (the gaps as CSV or Excel)
 *   GET    /migration/runs/{id}/value-candidates (source values of one target field, for the value map)
 *   GET/POST/PUT/DELETE /migration/field-map    (source field to target field, per object and target type)
 *   POST   /migration/field-map/seed            (propose the field map from the analysed source)
 *   GET/PUT/DELETE /migration/value-map         (source value to target value, per target field)
 *   POST   /migration/target-workbook/{version_id}/check   (what a finished run can fill in the new system's workbook)
 *   POST   /migration/target-workbook/{version_id}/export  (that data in the workbook's own columns, as Excel or a zip of CSV)
 *   GET/POST /migration/templates/{module}       (the template library: kept target templates, one row per version)
 *   GET    /migration/templates/{module}/fields  (dictionary fields an unresolved column may be mapped to)
 *   GET    /migration/templates/{module}/blank   (a blank template built from the dictionary and the rules)
 *   GET    /migration/templates/{module}/collection   (a data-collection template from a SuccessFactors destination's catalogue)
 *   GET    /migration/templates/{module}/{id}/file     (the template as uploaded)
 *   PUT    /migration/templates/{module}/{id}/mapping  (corrections to unresolved columns, kept per tenant)
 *   GET/PUT /migration/mapping-packs/{id}, POST .../validate  (a mapping pack, its versions, an edit, its names checked)
 *   POST   /migration/source-profiles/sniff, /dry-run  (profile an export or SQLite upload; dry-run it through a pack)
 *   POST   /migration/templates/{module}/{id}/check    (what the latest finished run fills, approved cleansing applied)
 *   POST   /migration/templates/{module}/{id}/export   (the filled template, with held rows on a Held back tab)
 */
import { uploadApiClient } from "@/lib/api/client";
import type { KeyMapping } from "./compare";
import { v2Get, v2Send } from "./client";
import { v2Download } from "./download";
import { fixtureActive } from "./fixture";
import { fixtureWrite } from "./fixtures";
import { fixtureSniff, fixtureSourceDryRun, fixtureWorkbookReport } from "./fixtures/migration";
import { loadAndWait } from "./loads";

const P = "/migration";

export type MigrationMode = "source_to_source" | "source_to_destination" | "s4_dry_run";

export interface MigrationRun {
  id: string;
  mode: MigrationMode;
  source_system_id: string | null;
  dest_system_id: string | null;
  source_version_id: string | null;
  target_release: string | null;
  target_connected: boolean | null;
  modules: string[];
  status: string;
  readiness_verdict: "go" | "conditional" | "no-go" | null;
  readiness_score: number | null;
  critical_count: number | null;
  records_total: number | null;
  records_blocked: number | null;
  error_detail: string | null;
  created_at: string | null;
  completed_at: string | null;
  /** The wave the run belongs to; a fix batch can only be drafted for a wave's run. */
  wave_id?: string | null;
  /** The agreed key forecast applied to this run, per module (Wave 6). Absent when none is agreed. */
  key_mapping?: Record<string, KeyMapping> | null;
}

export interface GapGroup {
  module: string;
  gap_type: string;
  severity: string;
  grounded: boolean;
  n: number;
  records: number;
  fields: number;
}

export interface MigrationRunDetail {
  run: MigrationRun;
  gap_breakdown: GapGroup[];
  structural_critical: number;
}

export interface MigrationFinding {
  module: string;
  source_table: string | null;
  record_key: string | null;
  source_field: string | null;
  source_value: string | null;
  dest_table: string | null;
  target_field: string | null;
  target_value: string | null;
  gap_type: string;
  severity: string;
  detail: string | null;
  provenance: string | null;
  grounded: boolean;
}

export interface FindingQuery {
  module?: string;
  gap_type?: string;
  severity?: string;
  search?: string;
  limit?: number;
  offset?: number;
}

export interface LoadRecord {
  module: string;
  source_table: string | null;
  record_key: string;
  status: "load_fail" | "load_ready";
  reasons: string[];
}

export interface FieldDef {
  type: string | null;
  length: number | null;
  decimals: number | null;
  check_table: string | null;
  description: string | null;
}

export interface FieldMapping {
  id: string;
  module: string;
  source_field: string;
  dest_system_type: string;
  dest_table: string | null;
  dest_field: string | null;
  value_map: boolean | null;
  origin: string | null;
  transform_note: string | null;
  is_confirmed: boolean;
  source_def: FieldDef | null;
  target_def: FieldDef | null;
}

export interface ValueEntry {
  id: string;
  target_field: string;
  source_value: string;
  target_value: string;
  note: string | null;
  updated_at: string | null;
  /** proposed waits for a second person; the load reads confirmed entries only. */
  status?: "proposed" | "confirmed";
  /** How the pair was found: same key, same name, same behaviour, or typed by a person. Null or absent reads as manual. */
  match_basis?: "key" | "name" | "behaviour" | "manual" | null;
  proposed_by?: string | null;
  decided_by?: string | null;
}

export interface AnalyzeBody {
  mode: MigrationMode;
  source_system_id?: string;
  /** The source run to analyse. Absent: the latest complete run of the source system. */
  source_version_id?: string;
  dest_system_id?: string;
  target_release?: string;
  modules: string[];
}

/** sap/ddic.py RELEASE_FOR_SYSTEM: the dictionary release a system type loads into. */
export const RELEASE_FOR_SYSTEM: Record<string, "ecc6" | "s4hana"> = {
  ecc: "ecc6", ecc6: "ecc6", ewm: "ecc6", ewms: "ecc6", s4hana_onprem: "s4hana", s4hana_cloud: "s4hana", s4hana: "s4hana",
};
export const releaseFor = (systemType: string | null | undefined): "ecc6" | "s4hana" =>
  RELEASE_FOR_SYSTEM[systemType ?? ""] ?? "s4hana";

/** One load file handed over: a row of migration_export_files, written by the /export route. */
export interface LoadEvent {
  id: string;
  run_id: string;
  export_format: string;
  record_count: number;
  filename: string;
  exported_at: string | null;
  exported_by: string | null;
  exported_by_label: string | null;
  modules: string[];
  wave_id: string | null;
  wave_name: string | null;
  wave_stage: string | null;
  snapshot_kept: boolean;
}
export interface LoadHistoryPage { items: LoadEvent[]; total: number; limit: number; offset: number; next_offset: number | null }
export const getLoadEvents = () => v2Get<LoadHistoryPage>(`${P}/load-history`);

const run = (id: string) => `${P}/runs/${encodeURIComponent(id)}`;

export const getMigrationRuns = () => v2Get<{ runs: MigrationRun[] }>(`${P}/runs`);
export const getMigrationRun = (id: string) => v2Get<MigrationRunDetail>(run(id));
export const getMigrationFindings = (id: string, q: FindingQuery) => v2Get<{ total: number; items: MigrationFinding[] }>(`${run(id)}/findings`, { ...q });
export const getMigrationRecords = (id: string, status: LoadRecord["status"], offset = 0) =>
  v2Get<{ total: number; rows: LoadRecord[] }>(`${run(id)}/records`, { status, limit: 50, offset });
export const getValueCandidates = (id: string, targetField: string) =>
  v2Get<{ target_field: string; values: { source_value: string; records: number }[] }>(`${run(id)}/value-candidates`, { target_field: targetField });
export const exportMigrationFindings = (id: string, q: FindingQuery) =>
  v2Download(`${run(id)}/findings/export`, { format: "xlsx", ...q, limit: undefined, offset: undefined }, `migration-findings-${id}.xlsx`);
/** One object of GET /migration/load-order: the tables it loads, in order. Static; go and no-go state is on /load-plan. */
export interface LoadOrderObject { module: string; anchor: string; tables: string[] }
export const getLoadOrder = (modules?: string[]) => v2Get<{ objects: LoadOrderObject[] }>(`${P}/load-order`, modules?.length ? { modules: modules.join(",") } : undefined);
export type LoadFileFormat = "csv" | "xlsx";
/** Target load files for the records without blocking gaps; csv arrives as a zip (migration.py export). */
export const exportLoadFiles = (id: string, fmt: LoadFileFormat) =>
  v2Download(`${P}/export/${encodeURIComponent(id)}/${fmt}`, undefined, `migration_${id}.${fmt === "xlsx" ? "xlsx" : "zip"}`);

/** GET /migration/runs/{id}/realignment.{fmt}: the configuration realignment report (unmapped values, applied mappings). Needs export. */
export const downloadRealignment = (id: string, fmt: "xlsx" | "pdf") =>
  v2Download(`${run(id)}/realignment.${fmt}`, undefined, `config_realignment_${id}.${fmt}`);

/** GET /migration/runs/{id}/dry-run/{fmt}: the S/4 dry-run report (summary, rules hit, failing records); only for an analysed s4_dry_run run (409 otherwise). */
export const exportDryRunReport = (id: string, fmt: "xlsx" | "pdf") =>
  v2Download(`${run(id)}/dry-run/${fmt}`, undefined, `s4_dry_run_${id}.${fmt}`);

export interface WorkbookSheet {
  name: string;
  kind: string;
  /** The source table that fills the sheet; null when nothing in the run does. */
  table: string | null;
  columns: number;
  added_keys: string[];
  matched: number;
  rows: number;
  ready: number;
  held: number;
  known: boolean;
  /** `learned`: the column was added to the extraction from a workbook and arrives with the next run. */
  /** `not_in_system`: the column was learned, but the source system did not return the field on the last run. */
  /** `candidates`: the column's field is on several of the object's tables in DD03L, so none was chosen. */
  unmapped: { id: string; label: string; mandatory: boolean; learned?: boolean; not_in_system?: boolean; candidates?: string[] }[];
}
export type WorkbookFormat = LoadFileFormat | "source";
export interface WorkbookHeldRow { sheet: string; record: string; field: string; reason: string }
export interface WorkbookReport {
  summary: { sheets: number; filled_sheets: number; columns: number; matched_columns: number; mandatory_unmapped: number; rows: number; ready: number; held: number; mandatory_sheets_empty: number; mapped_values: number };
  /** What the upload was read as, and whether it can come back in that layout (`written_as` is the file extension). */
  format: { id: string; same: boolean; written_as: string; skipped: string[] };
  /** Columns a country rule covers on a sheet that does not show the record's country. */
  country_unchecked: { sheet: string; id: string; label: string }[];
  sheets: WorkbookSheet[];
  reasons: Record<string, number>;
  /** The first 200 held rows; `held_total` counts them all. */
  held: WorkbookHeldRow[];
  held_total: number;
  /** Columns Meridian added to the extraction for this system; `waiting` are not in this run yet. */
  learned?: { new: number; waiting: number; missing?: number; system_id: string | null; modules: string[] };
}
/** How a load file is built: a full load replaces each person's history, an incremental one loads rows changed on or after `since`. */
export interface LoadOptions { load_mode: "full" | "incremental"; since?: string | null }
export const loadParams = (o?: LoadOptions) => (o ? { load_mode: o.load_mode, ...(o.load_mode === "incremental" && o.since ? { since: o.since } : {}) } : {});
const workbookForm = (file: File) => { const form = new FormData(); form.append("file", file); return form; };
/** Reads the new system's workbook against a finished run. Nothing is stored. */
export async function checkTargetWorkbook(versionId: string, file: File, opts?: LoadOptions): Promise<WorkbookReport> {
  if (fixtureActive()) return fixtureWorkbookReport();
  const { data } = await uploadApiClient.post<WorkbookReport>(`/api/v1${P}/target-workbook/${encodeURIComponent(versionId)}/check`, workbookForm(file), { params: loadParams(opts), headers: { "Content-Type": "multipart/form-data" } });
  return data;
}
/** The run's data in the workbook's own columns; csv arrives as a zip. */
export const exportTargetWorkbook = (versionId: string, file: File, fmt: WorkbookFormat, writtenAs = "zip", opts?: LoadOptions) =>
  v2Download(`${P}/target-workbook/${encodeURIComponent(versionId)}/export`, { format: fmt, ...loadParams(opts) }, `target_workbook_${versionId}.${fmt === "source" ? writtenAs : fmt === "xlsx" ? "xlsx" : "zip"}`, "post", workbookForm(file));

export interface TemplateCoverage {
  columns: number;
  matched: number;
  sheets: { name: string; table: string | null; columns: number; matched: number; unmapped: { header: string; id: string; label: string; mandatory: boolean }[] }[];
}
export interface TargetTemplate {
  id: string;
  name: string;
  version: number;
  filename: string;
  size_bytes: number;
  coverage: TemplateCoverage | null;
  /** "sheet::header" to TABLE.FIELD, set by a person for columns the template did not resolve. */
  column_map: Record<string, string>;
  last_fill_at: string | null;
  last_fill_version_id: string | null;
  created_by: string | null;
  created_at: string;
}
export interface TemplateField { field: string; description: string; key: boolean; table_description: string }
const tpl = (module: string, id?: string) => `${P}/templates/${encodeURIComponent(module)}${id ? `/${encodeURIComponent(id)}` : ""}`;
export const getTemplates = (module: string) => v2Get<{ module: string; templates: TargetTemplate[] }>(tpl(module));
/** Where the load files go. It picks the dictionary release templates and mappings resolve against. */
export type Destination = "s4hana" | "ecc" | "successfactors";
export interface TargetChoice { destination?: Destination | null; system_id?: string | null }
const targetParams = (o?: TargetChoice) => ({ ...(o?.destination ? { destination: o.destination } : {}), ...(o?.system_id ? { system_id: o.system_id } : {}) });
export const getTemplateFields = (module: string, target?: TargetChoice) => v2Get<{ fields: TemplateField[]; destination?: Destination; release?: string }>(`${tpl(module)}/fields`, targetParams(target));
export async function uploadTemplate(module: string, file: File, name: string): Promise<{ id: string; name: string; version: number; coverage: TemplateCoverage }> {
  if (fixtureActive()) return { id: "tpl-new", name: name || file.name, version: 1, coverage: { columns: 0, matched: 0, sheets: [] } };
  const { data } = await uploadApiClient.post(`/api/v1${tpl(module)}`, workbookForm(file), { params: { name }, headers: { "Content-Type": "multipart/form-data" } });
  return data;
}
export const saveTemplateMapping = (module: string, id: string, columns: Record<string, string>, target?: TargetChoice) =>
  v2Send<{ column_map: Record<string, string>; coverage: TemplateCoverage }>("PUT", `${tpl(module, id)}/mapping`, { columns }, targetParams(target));
export const checkTemplate = (module: string, id: string, opts?: LoadOptions) => v2Send<WorkbookReport & { version_id: string; cleansed?: { approved: number; cells_changed: number } }>("POST", `${tpl(module, id)}/check`, {}, loadParams(opts));
/** `allEntities` gives every SuccessFactors entity the dictionary describes, each marked as generated. */
export const downloadBlankTemplate = (module: string, allEntities = false, target?: TargetChoice) => {
  const params = { ...(allEntities ? { all_entities: "true" } : {}), ...targetParams(target) };
  return v2Download(`${tpl(module)}/blank`, Object.keys(params).length ? params : undefined, `${module}_template.xlsx`);
};
/** A shipped or saved mapping pack (GET /migration/mapping-packs). */
/** A Migration Cockpit object of a pack's target map and the entities its staging tables pair with (move_join.OBJECTS). */
export interface MoveObject { key: string; name: string; entities: string[] }
export interface MappingPackEntry {
  pack: string; title?: string | null; shipped: boolean; source_type?: string | null; latest_version?: number | null;
  /** The canonical model it maps into (hr, material, finance, documents, operations, business_partner). */
  canonical: string; target?: string | null; slice?: string | null;
  objects: MoveObject[]; gaps: { key: string; text: string }[];
}
export const getMappingPacks = () => v2Get<{ packs: MappingPackEntry[]; canonical: string[]; models: Record<string, string[]> }>(`${P}/mapping-packs`);
/** One pack with its saved versions (GET /migration/mapping-packs/{id}); `body` is the pack as JSON. */
export interface MappingPackVersion { version: number; sha256: string; note?: string | null; saved_by?: string | null; saved_at: string }
export interface MappingPack { pack: string; version: number | null; body: Record<string, unknown>; sha256: string; versions: MappingPackVersion[]; canonical?: string; canonical_tables?: string[] }
export interface PackIssue { level: "error" | "warning"; where: string; name: string; message: string }
export interface PackValidation { valid: boolean; errors: PackIssue[]; warnings: PackIssue[]; checked: { source: boolean; target: boolean }; counts: Record<string, number>; target_note?: string }
const pk = (id: string) => `${P}/mapping-packs/${encodeURIComponent(id)}`;
export const getMappingPack = (id: string) => v2Get<MappingPack>(pk(id));
/** Save an edit as the next version (needs manage_rules). */
export const saveMappingPack = (id: string, body: Record<string, unknown>, note: string) =>
  v2Send<{ pack: string; version: number; sha256: string }>("PUT", pk(id), { body, note: note || null });
/** Every name the pack uses against a destination's cached catalogue and, for a file pack, a profile's columns. */
export const validateMappingPack = (id: string, o: { targetSystemId?: string; columns?: Record<string, string[]> }) =>
  v2Send<PackValidation>("POST", `${pk(id)}/validate`, { target_system_id: o.targetSystemId || null, columns: o.columns ?? null });

/** How a source that is not SAP is read (api/services/migration/source_profiles.py). */
export interface SourceProfile {
  kind: "file" | "sqlite" | "connection";
  table: string;
  sheet?: string | null;
  source_table?: string;
  header_row?: number;
  delimiter?: string | null;
  encoding?: string | null;
  date_format?: string | null;
  date_columns: string[];
  decimal?: "," | null;
  keys: string[];
  columns: Record<string, string>;
}
export interface ProfileReport {
  rows: number; columns: string[]; date_cells_unparsed: number; columns_missing: string[];
  keys?: { columns: string[]; blank: number; repeated: number };
  format?: string; iso_columns?: string[]; ambiguous_formats?: string[];
}
export interface SniffResult { file: string; tables: { profile: SourceProfile; report: ProfileReport }[] }
export interface SourceDryRun {
  pack: string; version: number | null; clean: boolean;
  validation: { valid: boolean; counts: Record<string, number>; errors: PackIssue[] };
  entities: Record<string, { records: number; failed: number; warnings: number }>;
  errors_by_reason: Record<string, number>;
  checks_run: string[]; not_run: string[];
  profiles: Record<string, ProfileReport>;
  canonical_rows: Record<string, number>;
}
const SP = "/api/v1/migration/source-profiles";
/** A proposed profile per table of an uploaded export, workbook or SQLite database. Nothing is kept. */
export async function sniffSource(file: File): Promise<SniffResult> {
  if (fixtureActive()) return fixtureSniff(file.name);
  const { data } = await uploadApiClient.post(`${SP}/sniff`, workbookForm(file), { headers: { "Content-Type": "multipart/form-data" } });
  return data;
}
/** The file under its profiles through a mapping pack to the destination's rows, checked as the move's dry run checks them. Nothing is sent. */
export async function dryRunSource(file: File, spec: { pack: string; target_system_id: string; profiles: SourceProfile[] }): Promise<SourceDryRun> {
  if (fixtureActive()) return fixtureSourceDryRun(spec.pack);
  const form = workbookForm(file);
  form.append("spec", JSON.stringify(spec));
  const { data } = await uploadApiClient.post(`${SP}/dry-run`, form, { headers: { "Content-Type": "multipart/form-data" } });
  return data;
}
/** What a data-collection template for a SuccessFactors destination is built from. */
export interface CollectionOptions { destinationSystemId: string; allEntities?: boolean; pack?: string; prefillLatest?: boolean; rebaseTemplateId?: string }
/** A data-collection template for every writable set of the destination: its own headers, help and dropdowns, prefilled through the pack. */
export const downloadCollectionTemplate = (module: string, o: CollectionOptions) =>
  v2Download(`${tpl(module)}/collection`, {
    destination_system_id: o.destinationSystemId,
    ...(o.allEntities ? { all_entities: "true" } : {}),
    ...(o.pack ? { pack: o.pack } : {}),
    ...(o.pack && o.prefillLatest ? { prefill_from_version: "latest" } : {}),
    ...(o.rebaseTemplateId ? { rebase_template_id: o.rebaseTemplateId } : {}),
  }, `${module}_collection.xlsx`);
export const downloadTemplateFile = (module: string, t: TargetTemplate) => v2Download(`${tpl(module, t.id)}/file`, undefined, t.filename);
export const exportTemplate = (module: string, t: TargetTemplate, fmt: WorkbookFormat, opts?: LoadOptions) =>
  v2Download(`${tpl(module, t.id)}/export`, { format: fmt, ...loadParams(opts) }, `${t.name}_v${t.version}.${fmt === "csv" ? "zip" : "xlsx"}`, "post");

export const startMigration = (body: AnalyzeBody) => v2Send<{ run_id: string; status: string }>("POST", `${P}/analyze`, body);

export const getFieldMap = (module: string, destType: string) => v2Get<{ mappings: FieldMapping[] }>(`${P}/field-map`, { module, dest_system_type: destType });
export const addFieldMapping = (body: { module: string; dest_system_type: string; source_field: string; dest_table: string; dest_field: string; transform_note?: string }) =>
  v2Send<FieldMapping>("POST", `${P}/field-map`, body);
export const updateFieldMapping = (id: string, body: Partial<Pick<FieldMapping, "dest_table" | "dest_field" | "transform_note" | "is_confirmed">>) =>
  v2Send<FieldMapping>("PUT", `${P}/field-map/${encodeURIComponent(id)}`, body);
export const deleteFieldMapping = (id: string) => v2Send<unknown>("DELETE", `${P}/field-map/${encodeURIComponent(id)}`);
export const seedFieldMap = (module: string, destType: string, sourceSystemId?: string) =>
  v2Send<{ seeded: number }>("POST", `${P}/field-map/seed`, { module, dest_system_type: destType, source_system_id: sourceSystemId });

export const getValueMap = (module: string, targetField: string) => v2Get<{ entries: ValueEntry[] }>(`${P}/value-map`, { module, target_field: targetField });
export const saveValueMap = (module: string, targetField: string, entries: { source_value: string; target_value: string; note?: string }[]) =>
  v2Send<{ saved: number; status: string }>("PUT", `${P}/value-map`, { module, target_field: targetField, entries });
/** Four eyes: a different user from the one who proposed the entry approves or rejects it. */
export const decideValueEntry = (id: string, decision: "approve" | "reject") =>
  v2Send<{ id: string; status: string }>("POST", `${P}/value-map/${encodeURIComponent(id)}/decision`, { decision });
export const deleteValueEntry = (id: string) => v2Send<unknown>("DELETE", `${P}/value-map/${encodeURIComponent(id)}`);

// Post-load reconciliation: did the records the load files carried land in the target system (migration.py).
export type ReconKind = "missing" | "differing" | "unexpected";

export interface ReconField {
  field: string;
  description: string;
  in_target_extract: boolean;
  compared: number;
  matched: number;
  differing: number;
  /** Differences explained by an expected cause (padding, case, mapping, truncation, format). Absent on older results. */
  expected_differences?: number;
  real_differences?: number;
}

export interface ReconTable {
  table: string;
  description: string;
  comparable: boolean;
  /** Why the table could not be compared (no_key_in_dictionary, key_not_in_load, target_extract_incomplete, ...). */
  reason: string | null;
  key_fields: string[];
  expected: number;
  found: number;
  missing: number;
  unexpected: number;
  duplicate_expected: number;
  duplicate_found: number;
  fields: ReconField[];
  records_total: Record<ReconKind, number>;
  capped: boolean;
  unmapped_keys?: string[];
  expected_differences?: number;
  real_differences?: number;
  /** Differences per cause: alpha_padding, case, value_mapping, truncation, number_format, date_format, real. */
  causes?: Record<string, number>;
}

export interface ReconReason {
  check_id: string;
  description: string | null;
  severity: string;
  dimension: string;
  source_pass_rate: number | null;
  target_pass_rate: number | null;
  change: number;
}

export interface ReconScores {
  module: string;
  source: number | null;
  projected: number | null;
  /** Null when the target has no completed analysis (actual_reason says why); never estimated. */
  actual: number | null;
  actual_reason: "no_target_analysis" | "no_target_findings_for_module" | null;
  reasons: ReconReason[];
}

export interface Reconciliation {
  reconciliation_id: string;
  run_id: string;
  status: "queued" | "running" | "done" | "failed";
  error_detail: string | null;
  target_system_id: string | null;
  target_version_id: string | null;
  target_synced_at: string | null;
  created_at: string;
  completed_at: string | null;
  /** A target extraction newer than the one compared has landed since. */
  stale: boolean;
  latest_target_synced_at: string | null;
  record_cap: number | null;
  summary: { tables?: number; comparable?: number; expected?: number; found?: number; missing?: number; unexpected?: number; differing_fields?: number; expected_differences?: number; real_differences?: number;
    /** What the expected side was built from: the files exported (snapshot) or the mappings as they stand (rebuilt). Absent on older results. */
    basis?: "snapshot" | "rebuilt"; snapshot_export_id?: string; snapshot_exported_at?: string; snapshot_skipped?: string;
    /** The newest export kept no copy: over the size limit, a storage failure, or removed. */
    newest_export_no_copy?: boolean };
  tables: ReconTable[];
  scores: ReconScores[];
  /** Started by a finished target analysis, not by a person. */
  automatic: boolean;
  /** It failed because the target system has no completed analysis: extracting it is the one action. */
  needs_target_extraction: boolean;
  /** The reconciliation before this one, counts only. Null when there is none. */
  previous: { created_at: string; summary: Reconciliation["summary"] } | null;
  /** Four-eyes sign-off: who ran it and who accepted it (never the same user). */
  requested_by?: string | null;
  accepted_by?: string | null;
  accepted_by_label?: string | null;
  accepted_at?: string | null;
}

export interface ReconRecord {
  kind: ReconKind;
  key: string;
  source_record: string | null;
  field: string | null;
  expected: string | null;
  found: string | null;
  withheld?: boolean;
  /** Why a differing value differs: an expected cause, or real. Absent on older results and on missing/unexpected rows. */
  cause?: ReconCause | null;
  /** The target field's dictionary entry the cause was judged against. */
  ddic?: ReconDdic | null;
}

export type ReconCause = "alpha_padding" | "case" | "value_mapping" | "truncation" | "number_format" | "date_format" | "real";

export interface ReconDdic {
  description: string;
  type: string | null;
  length: number | null;
  conversion_exit: string | null;
  lowercase: boolean | null;
}

export interface ReconRecordsPage {
  table: string | null;
  kind: ReconKind | null;
  total: number;
  capped: boolean;
  record_cap: number | null;
  rows: ReconRecord[];
}

export const getReconciliation = (id: string) => v2Get<Reconciliation>(`${run(id)}/reconciliation`);
/** The four-eyes state of one load, held on the server: who prepared it and, once decided, who approved or rejected it. */
export interface LoadApproval {
  run_id: string;
  prepared_by: string | null;
  prepared_by_label: string | null;
  prepared_at: string | null;
  decision: "approved" | "rejected" | null;
  decided_by: string | null;
  decided_by_label: string | null;
  decided_at: string | null;
  comment: string | null;
  /** The run's last dry-run filled workbook and the decision bound to its bytes; the run's approval never covers it. */
  workbook?: WorkbookApproval | null;
}
/** A filled workbook as its approver sees it: which file (name, sha256), its rows per table and its dry-run findings. */
export interface WorkbookApproval {
  sha256: string;
  name: string;
  uploaded_by: string | null;
  uploaded_by_label: string | null;
  uploaded_at: string;
  tables: Record<string, number>;
  ok: boolean;
  checks_failed: number;
  target_errors: number;
  target_warnings: number;
  decision: "approved" | "rejected" | null;
  decided_by: string | null;
  decided_by_label: string | null;
  decided_at: string | null;
  comment: string | null;
}
export const getLoadApproval = (id: string) => v2Get<LoadApproval>(`${run(id)}/load-approval`);
/** ``workbookSha256``: decide on the run's last dry-run filled workbook, those exact bytes, not on the run. */
export const decideLoad = (id: string, decision: "approved" | "rejected", comment?: string, workbookSha256?: string) =>
  v2Send<LoadApproval>("POST", `${run(id)}/load-approval`, { decision, comment: comment ?? null, ...(workbookSha256 ? { workbook_sha256: workbookSha256 } : {}) });
export const acceptReconciliation = (id: string) => v2Send<Reconciliation>("POST", `${run(id)}/reconciliation/accept`);
export const startReconciliation = (id: string) => v2Send<{ reconciliation_id: string; task_id: string | null; status: string }>("POST", `${run(id)}/reconcile`);

export interface StagingCheck {
  table: string; staging_table: string; rows: number; ok: boolean; columns: string[]; unknown_columns: string[]; missing_keys: string[];
  blank_keys: Record<string, number>; too_long: Record<string, number>; tab_or_newline_values: number; rows_over_512: number;
  target_errors?: number; target_warnings?: number; target_rules?: { rule: string; records: number; severity: string; /** The rule's text: what it judges. */ message?: string; message_key?: string | null; message_params?: Record<string, string> | null; message_texts?: string[] | null; }[];
  /** SQL path (KBA 3588725): blanks written as the column default or DDIC initial value, NUMC given leading zeros,
   * NUMC values that are not digits and blanks in NOT NULL columns without a default (both block the load). */
  transport?: "tab512" | "sql" | "file"; defaults?: Record<string, number>; numc_padded?: Record<string, number>;
  numc_not_digits?: Record<string, number>; not_null_blank?: Record<string, number>;
}
export interface StagingResult {
  table: string; status: "written" | "checked" | "error" | "refused" | "skipped" | "rolled_back"; reason?: string; rows?: number; messages?: { type: string | null; message: string | null }[];
}
export interface StagingReport {
  checks: StagingCheck[]; unmatched: string[]; ok: boolean; function: string | null; results: StagingResult[]; status?: string; reason?: string;
  /** The staging path checked or loaded, the sha256 of the rows a load sends (what the approver approves) and the
   * transaction's end: committed, or rolled back when a table failed. */
  path?: StagingPath; rows_sha256?: string; finish?: { committed: boolean; rolled_back: boolean };
  /** The target's DDIC rules run on every record first: their count, how many could not run, and whether they are older than its DDIC. */
  target_rules?: { rules: number; not_run?: number; stale?: boolean; note?: string };
  source?: "run" | "filled";
  /** A filled workbook's dry run: the sha256 and counts kept on the run for its approver. */
  workbook?: { sha256: string; name: string; at: string; tables: Record<string, number>; ok: boolean; checks_failed: number; target_errors: number; target_warnings: number };
  /** A move slice's pack: its consistency checks (errors block the load) and what the chosen object still misses. */
  move?: MoveCheck;
}
/** One move consistency finding in the contract every rule finding carries (sap/dictionaries/migration/move_checks.yaml). */
export interface MoveFinding {
  id: string; table: string; level: "error" | "warning"; message: string;
  /** Stable id of the message, why it matters, fix and source in lib/v2/i18n/move (check.<model>.<key>); the values
   * a message built from them holds fill its placeholders. */
  message_id: string; message_vars: Record<string, string>;
  /** The canonical table's description, in words (catalogue id table.<model>.<table>). */
  table_text: string;
  /** Failing keys (rows, for the rule-shaped slices) over the rows checked: the pass rate's numerator and denominator. */
  failed: number; checked: number; pass_rate: number;
  /** Every failing key, fields joined by |. */
  keys: string[];
  severity: "critical" | "high" | "medium" | "low"; dimension: "completeness" | "validity" | "consistency" | "accuracy" | "uniqueness" | "timeliness";
  why_it_matters: string; fix: string; rule_authority: "s4hana_migration" | "sap_hard_constraint" | "best_practice"; source: string;
  /** The source as the registry writes it ("[MO] p.95"): the interface reads the citation out itself. */
  cite: string;
  /** The Meridian object the finding counts against in the worklist and the readiness forecast. */
  module: string;
}
export interface MoveConsistency {
  checks: number | null; rows_checked: number; pass_rate: number; evaluated: { id: string; table: string; checked: number; failed: number }[];
  errors: number; warnings: number; not_run: { id: string; table: string; reason: string }[]; findings: MoveFinding[];
}
/** What the dry run kept as record issues of the run's source analysis run. */
export interface MoveIssues {
  status: "written" | "skipped" | "failed"; reason?: "no_source_run" | "no_consistency" | "store_failed";
  version_id?: string; scope?: string; checks?: number; failing_records?: number; created?: number; reopened?: number; resolved?: number;
}
/** `via_id`: the stable id of `via` in lib/v2/i18n/move. `objects` are refs (target:key), the ids of `names`. */
export interface MovePrerequisite { objects: string[]; names: string[]; entity: string; via: string; via_id: string }
export interface MoveCheck {
  pack: string; target: string; object: string | null;
  /** Null for a filled workbook: it holds target rows, not the source tables the pack reads. */
  consistency: MoveConsistency | null; consistency_source: "run" | "filled"; missing_prerequisites: MovePrerequisite[];
  issues?: MoveIssues;
}
/** The pack and object of a move slice (M1-M5) a staging call runs with. */
export interface MoveChoice { pack?: string; object?: string }
const moveParams = (m?: MoveChoice) => ({ ...(m?.pack ? { pack: m.pack } : {}), ...(m?.pack && m.object ? { move_object: m.object } : {}) });
export interface MoveOrderObject { ref: string; target: string; key: string; name: string; slice: string; wave: number; prerequisites: MovePrerequisite[]; missing: MovePrerequisite[] }
export interface MoveOrder { pack: string; target: string; objects: MoveOrderObject[]; entities: string[]; loaded: string[]; object: string | null; missing: MovePrerequisite[] }
/** The pack's cross-object load order and what this run's target has had loaded into staging so far. Reads Meridian only. */
export const getMoveOrder = (id: string, pack: string, object?: string) =>
  v2Get<MoveOrder>(`${run(id)}/staging/move-order`, { pack, ...(object ? { move_object: object } : {}) });
/** How the run's records reach the Migration Cockpit's staging tables: the Cockpit's own template file (default,
 * Meridian writes nothing to SAP), SQL into the remote SAP HANA staging schema, or the legacy customer function module. */
export type StagingPath = "cockpit_file" | "hana_sql" | "function_module";
/** The live paths: Meridian itself writes to SAP. */
export type LiveStagingPath = Exclude<StagingPath, "cockpit_file">;
export interface StagingPathInfo {
  id: StagingPath; available: boolean; reason: string | null; certifiable: boolean; writes: boolean; source: string;
  interface: string | null; unverified: string[];
}
export interface StagingDatabase { host: string; port: number; user: string; schema: string; encrypt: boolean; validate_certificate: boolean }
export interface StagingPaths {
  default: StagingPath; driver_installed: boolean; paths: StagingPathInfo[]; staging_db: StagingDatabase | null;
  target: { id: string | null; name: string | null; system_type: string | null; environment: string | null } | null;
}
export const getStagingPaths = (id: string) => v2Get<StagingPaths>(`${run(id)}/staging/paths`);
/** Dry run: what the staging tables would refuse, checked for the path. Writes nothing; keeps the rows' sha256 for the approver. */
export const getStagingDryRun = (id: string, migrationObject?: string, move?: MoveChoice, path?: LiveStagingPath) =>
  v2Get<StagingReport>(`${run(id)}/staging`, { ...(migrationObject ? { migration_object: migrationObject } : {}), ...moveParams(move), ...(path ? { path } : {}) });
/** Test run of the run's rows in the target's staging tables (answered at once). */
export const startStagingLoad = (id: string, body: { testrun: boolean; migration_object?: string; tables?: Record<string, string>; pack?: string; move_object?: string; path?: LiveStagingPath }) => v2Send<StagingReport>("POST", `${run(id)}/staging/load`, body);
/** The real load into the staging tables: the approved payload of the dry run (the rows' or the workbook's sha256),
 * queued for the worker through the load family; resolves with the load's report when the job finishes. */
export const loadStaging = (id: string, sha256: string, o: { path?: LiveStagingPath; migration_object?: string; pack?: string; move_object?: string }) =>
  loadAndWait<StagingReport>(id, "staging", { records_sha256: sha256, ...o });
/** The target's remote SAP HANA staging schema (path hana_sql); the password is never returned. */
export interface StagingDatabaseOut { id: string; staging_db: StagingDatabase | null; has_password: boolean }
const stagingDb = (systemId: string) => `/systems/${encodeURIComponent(systemId)}/staging-database`;
export const getStagingDatabase = (systemId: string) => v2Get<StagingDatabaseOut>(stagingDb(systemId));
/** ``password`` omitted keeps the stored one. */
export const saveStagingDatabase = (systemId: string, body: StagingDatabase & { password?: string }) => v2Send<StagingDatabaseOut>("PUT", stagingDb(systemId), body);
export const removeStagingDatabase = (systemId: string) => v2Send<StagingDatabaseOut>("DELETE", stagingDb(systemId));
/** Multipart POST on a run's staging routes; in fixture mode the in-memory fixture answers. */
async function stagingPost<T>(id: string, rest: string, form: FormData): Promise<T> {
  if (fixtureActive()) return fixtureWrite<T>("POST", `${run(id)}${rest}`, Object.fromEntries(form.entries()), {});
  const { data } = await uploadApiClient.post<T>(`/api/v1${run(id)}${rest}`, form, { headers: { "Content-Type": "multipart/form-data" } });
  return data;
}
const stagingForm = (parts: Record<string, File | string | boolean | null | undefined>) => {
  const form = new FormData();
  for (const [k, v] of Object.entries(parts)) if (v !== null && v !== undefined && v !== "") form.append(k, typeof v === "boolean" ? String(v) : v);
  return form;
};
export interface StagingRulesOut { summary: Record<string, unknown>; gaps: string[]; system_id: string; staging_tables: number; mandatory: number }
/** The target's DDIC rules, generated with the Cockpit object's staging tables and the template's mandatory fields. */
export const generateStagingRules = (id: string, o: { template?: File | null; migrationObject?: string }) =>
  stagingPost<StagingRulesOut>(id, "/staging/target-rules", stagingForm({ template: o.template, migration_object: o.migrationObject }));
/** The collection workbook of the Cockpit object, prefilled through the chosen mapping pack. */
export const downloadStagingTemplate = (id: string, o: { template?: File | null; pack?: string; migrationObject?: string; moveObject?: string }) =>
  v2Download(`${run(id)}/staging/template`, undefined, `collection_${id}.xlsx`, "post", stagingForm({ template: o.template, pack: o.pack, migration_object: o.migrationObject, move_object: o.pack ? o.moveObject : undefined }));
/** Dry run of a filled collection workbook of this run. Writes nothing. */
/** ``path`` cockpit_file with the project's ``template`` checks the workbook against the template alone, connecting to nothing. */
export const checkFilledStaging = (id: string, file: File, migrationObject?: string, move?: MoveChoice, path?: StagingPath, template?: File | null) =>
  stagingPost<StagingReport>(id, "/staging/filled", stagingForm({ filled: file, migration_object: migrationObject, ...moveParams(move), path, template }));
/** A filled collection workbook into the staging tables (or a test run), with the approval of its bytes. */
export const loadFilledStaging = (id: string, file: File, testrun: boolean, migrationObject?: string, move?: MoveChoice, path?: LiveStagingPath) =>
  stagingPost<StagingReport>(id, "/staging/filled/load", stagingForm({ filled: file, testrun, migration_object: migrationObject, ...moveParams(move), path }));
/** The approved filled workbook written into the project's own Cockpit template, for the customer to upload in the
 * Migration Cockpit. Refused unless a second user approved these exact bytes for this target. */
export const downloadCockpitFile = (id: string, filled: File, template: File) =>
  v2Download(`${run(id)}/staging/template/cockpit-file`, undefined, template.name, "post", stagingForm({ filled, template }));
export interface StagingReconcile {
  summary: { records: number; found: number; missing: number; records_with_diffs: number; unreadable_tables?: Record<string, string> };
  records: { record_key: string; module: string; found: boolean | null; diff_fields: string[] }[]; records_truncated: boolean;
  undo: { items: number; not_undoable: number; reasons: string[]; notes: string[] };
  source: "run" | "filled" | "odata"; by: string | null; at: string;
  /** A move slice's read-back of the target's own tables after the Cockpit's Execute (with a pack). */
  move?: MoveReconcile | null; move_note?: string | null;
}
export interface MoveReconcilePart {
  name: string; kind: "masters" | "totals"; records: number; found: number; missing: number; differ: number;
  unreadable: Record<string, string>; rows: { entity: string; key: string; found: boolean | null; diff: string[] }[]; notes: string[];
}
export interface MoveReconcile { pack: string; target: string; parts: MoveReconcilePart[]; ok: boolean }
/** The staging tables read back after a load; kept on the run. With a move slice's pack, the target's own tables too. */
export const reconcileStaging = (id: string, filled?: File | null, pack?: string) => stagingPost<StagingReconcile>(id, "/staging/reconcile", stagingForm({ filled, pack }));
export const getStagingReconcile = (id: string) => v2Get<{ result: StagingReconcile | null }>(`${run(id)}/staging/reconcile`);
/** A draft write-back batch that undoes the load, for a second person to approve; refused with the reasons when nothing can be undone. */
export const draftStagingUndo = (id: string) => v2Send<{ batch_id: string; items: number }>("POST", `/sap-loads/staging/${encodeURIComponent(id)}/undo`);
export const getReconciliationRecords = (id: string, q: { table?: string; kind?: ReconKind; offset?: number; limit?: number; real_only?: boolean }) =>
  v2Get<ReconRecordsPage>(`${run(id)}/reconciliation/records`, { ...q, real_only: q.real_only ? "true" : undefined });
export const exportReconciliation = (id: string) =>
  v2Download(`${run(id)}/reconciliation/export`, undefined, `post_load_reconciliation_${id}.xlsx`);
export const extractMigrationTarget = (id: string) => v2Send<{ job_id: string; version_id: string; status: string; modules: string[] }>("POST", `${run(id)}/extract-target`);
export const deleteMigrationRun = (id: string) => v2Send<unknown>("DELETE", run(id));
