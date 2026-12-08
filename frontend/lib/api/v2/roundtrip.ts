/**
 * Clean in Excel, upload back, re-score (api/routes/upload.py).
 *   POST /upload/roundtrip  multipart: file (.xlsx or .csv), parent_version_id (only when the file carries no marker)
 *        The edited migration template or cleaning workbook becomes the next run of the same lineage and is analysed at
 *        once. 422 {error: "parent_required"} means the file does not say which run it came from.
 *        module (optional) names the object when the run holds several and the file carries no marker.
 *        A 422 detail may carry `fix` (what to do) and `unmatched_rows` (rows with sheet, row number and reason).
 */
import { uploadApiClient } from "@/lib/api/client";
import { fixtureActive } from "./fixture";
import { getVersionsPage } from "./runs";
import { v2Download } from "./download";
import { tableCsv } from "@/lib/v2/grid-export";
import { matchColumns, type MatchResponse } from "@/lib/api/upload";
import { readHead } from "@/lib/api/next/upload";
import canned from "./fixtures/upload-checks.json";

/** GET /reports/{run}/cleaning/{module}.xlsx: the cleaning workbook for one object of one run, ready to edit and upload back. */
export const downloadCleaningWorkbook = (runId: string, module: string) =>
  v2Download(`/reports/${encodeURIComponent(runId)}/cleaning/${encodeURIComponent(module)}.xlsx`, undefined, `cleaning_${module}.xlsx`);

export interface RoundTripResult {
  version_id: string;
  job_id: string | null;
  status: string;
  parent_version_id: string;
  kind: "template" | "cleaning";
  applied: number;
  unchanged: number;
  unmatched: number;
  /** Sheet name to the columns that map to no SuccessFactors field; those columns were not read. */
  unmapped: Record<string, string[]>;
  /** Sheet name to the reason it was not read. */
  skipped: Record<string, string>;
  no_table: string[];
  no_field: string[];
  /** The rows that changed nothing because they matched nothing, with sheet, Excel row number and reason (at most 200). */
  unmatched_rows?: RejectedRow[];
}

/** One rejected row of an uploaded workbook. `row` is the Excel row number; 0 when the row could not be located. */
export interface RejectedRow {
  sheet: string;
  row: number;
  table: string;
  key: string;
  field: string;
  reason: string;
}

type Detail = { error?: string; detail?: unknown; fix?: unknown; unmatched_rows?: unknown };
const detailOf = (err: unknown) => (err as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail;

/** True when the API says the file names no parent run, so the person must choose one. */
export function needsParent(err: unknown): boolean {
  const detail = (err as { response?: { data?: { detail?: { error?: string } } } } | null)?.response?.data?.detail;
  return detail?.error === "parent_required";
}

/** The sentence a rejected upload carries: the API's plain sentence, or the `detail` of its structured error. */
export function uploadSentence(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail;
  if (typeof detail === "string" && detail.trim()) return detail;
  const inner = (detail as { detail?: unknown } | null)?.detail;
  return typeof inner === "string" && inner.trim() ? inner : fallback;
}

/** What to do about a rejected upload, when the API says. */
export function uploadFix(err: unknown): string | undefined {
  const fix = (detailOf(err) as Detail | null)?.fix;
  return typeof fix === "string" && fix.trim() ? fix : undefined;
}

/** The rows a rejected upload could not match, when the API lists them. */
export function uploadRows(err: unknown): RejectedRow[] {
  const rows = (detailOf(err) as Detail | null)?.unmatched_rows;
  return Array.isArray(rows) ? (rows as RejectedRow[]) : [];
}

const REJECTED_COLUMNS = [
  { key: "sheet", header: "Sheet" },
  { key: "row", header: "Row" },
  { key: "table", header: "Table" },
  { key: "key", header: "Record key" },
  { key: "field", header: "Field" },
  { key: "reason", header: "Reason" },
];

/** The rejected rows as CSV, for the person to download and fix. */
export const rejectedCsv = (rows: RejectedRow[]): string => tableCsv(REJECTED_COLUMNS, rows.map((r) => ({ ...r, row: r.row || null })));

const FLAGGED_COLUMNS = [
  { key: "table", header: "Table" },
  { key: "key", header: "Record key" },
  { key: "field", header: "Field" },
  { key: "description", header: "Field description" },
  { key: "reason", header: "Reason" },
];

/** The flagged cells of an upload check as CSV: only the rows to fix, never the whole workbook. `reason` maps the
 * reason code to the sentence the screen shows (flagReason), so the file reads the same as the screen. */
export const flaggedCsv = (cells: readonly FlaggedCell[], reason: (code: string) => string = (r) => r): string =>
  tableCsv(FLAGGED_COLUMNS, cells.map((c) => ({ ...c, description: c.description ?? "", reason: reason(c.reason) })));

export type CheckStatus = "pass" | "warn" | "fail";
export type CheckId = "fingerprint" | "run" | "template" | "columns" | "rows" | "keys" | "values" | "formulas";
/** One upload check. `detail` is a sentence with ids and counts only, never a cell value. */
export interface UploadCheck { id: CheckId; status: CheckStatus; detail: string }
/** A cell that fails a value check: ids and a reason code (long, type, formula, or the file's own refusal), never the value. */
export interface FlaggedCell { table: string; key: string; field: string; description?: string; reason: string }
export interface UploadChecks { verdict: CheckStatus; checks: UploadCheck[]; parent_version_id: string; latest_version_id: string | null; edits: number; flagged?: FlaggedCell[]; flagged_total?: number }

/** The checks a 422 `checks_failed` or `confirm_required` answer carries; null for any other error. */
export function checksOf(err: unknown): { error: string; checks: UploadCheck[] } | null {
  const d = (err as { response?: { data?: { detail?: { error?: string; checks?: UploadCheck[] } } } } | null)?.response?.data?.detail;
  return d?.checks && (d.error === "checks_failed" || d.error === "confirm_required") ? { error: d.error, checks: d.checks } : null;
}

const FIXTURE_IDS: CheckId[] = ["fingerprint", "run", "template", "columns", "rows", "keys", "values", "formulas"];
/** Fixture mode: a file named "warn" warns on the template, "bad" fails on the columns; any other file is the canned
 * clean answer of fixtures/upload-checks.json, which leaves a few flagged cells out so the rejection path shows. */
export function fixtureChecks(name: string, parent: string): UploadChecks {
  const at = name.includes("bad") ? "columns" : name.includes("warn") ? "template" : "";
  if (!at) return { ...(canned.clean as UploadChecks), parent_version_id: parent, latest_version_id: parent };
  const checks = FIXTURE_IDS.map((id): UploadCheck => ({ id, status: id !== at ? "pass" : name.includes("bad") ? "fail" : "warn", detail: "" }));
  return { verdict: checks.find((c) => c.id === at)!.status, checks, parent_version_id: parent, latest_version_id: parent, edits: 42 };
}

/** POST /upload/roundtrip/check: run every check on the file and change nothing. */
export async function checkCleaned(file: File, parentVersionId?: string, module?: string): Promise<UploadChecks> {
  if (fixtureActive()) return fixtureChecks(file.name, parentVersionId ?? "");
  const form = new FormData();
  form.append("file", file);
  if (parentVersionId) form.append("parent_version_id", parentVersionId);
  if (module) form.append("module", module);
  const { data } = await uploadApiClient.post<UploadChecks>("/api/v1/upload/roundtrip/check", form, { headers: { "Content-Type": "multipart/form-data" } });
  return data;
}

export async function uploadCleaned(file: File, parentVersionId?: string, module?: string, confirmWarnings = false, skipFlagged = false): Promise<RoundTripResult> {
  if (fixtureActive()) {
    const [after, before] = (await getVersionsPage({ limit: 2 })).versions;
    return { version_id: after.id, job_id: null, status: "pending", parent_version_id: parentVersionId ?? before.id, kind: "template", applied: 42, unchanged: 3, unmatched: 1, unmapped: {}, skipped: {}, no_table: [], no_field: [],
      unmatched_rows: [{ sheet: "MARA", row: 14, table: "MARA", key: "000000000010099", field: "MEINS", reason: "No record in the run has this key. The key was changed, or the record is not in this run." }] };
  }
  const form = new FormData();
  form.append("file", file);
  if (parentVersionId) form.append("parent_version_id", parentVersionId);
  if (module) form.append("module", module);
  if (confirmWarnings) form.append("confirm_warnings", "true");
  if (skipFlagged) form.append("skip_flagged", "true");
  const { data } = await uploadApiClient.post<RoundTripResult>("/api/v1/upload/roundtrip", form, { headers: { "Content-Type": "multipart/form-data" } });
  return data;
}

/** One file of a batch upload: `result` when it was applied, `error` when it was not. */
export interface RoundTripBatchItem {
  file_name: string;
  ok: boolean;
  parent_version_id?: string | null;
  result?: RoundTripResult | null;
  error?: string | null;
}
export interface RoundTripBatchResult { items: RoundTripBatchItem[]; succeeded: number; failed: number }

/** POST /upload/roundtrip/batch: several cleaned workbooks at once (1 to 20). One bad file does not stop the others. */
export async function uploadCleanedBatch(files: File[], parentVersionId?: string, module?: string, confirmWarnings = false, skipFlagged = false): Promise<RoundTripBatchResult> {
  if (fixtureActive()) {
    const items: RoundTripBatchItem[] = [];
    for (const f of files) {
      items.push(/bad/i.test(f.name)
        ? { file_name: f.name, ok: false, error: "The file has no sheet that matches this object." }
        : { file_name: f.name, ok: true, parent_version_id: parentVersionId ?? null, result: await uploadCleaned(f, parentVersionId, module) });
    }
    const succeeded = items.filter((i) => i.ok).length;
    return { items, succeeded, failed: items.length - succeeded };
  }
  const form = new FormData();
  for (const f of files) form.append("files", f);
  if (parentVersionId) form.append("parent_version_id", parentVersionId);
  if (module) form.append("module", module);
  if (confirmWarnings) form.append("confirm_warnings", "true");
  if (skipFlagged) form.append("skip_flagged", "true");
  const { data } = await uploadApiClient.post<RoundTripBatchResult>("/api/v1/upload/roundtrip/batch", form, { headers: { "Content-Type": "multipart/form-data" } });
  return data;
}

export type AgreementStatus = "matched" | "different" | "missing";
/** One cleaned cell: the value uploaded in the clean file and the value the later run holds (null when the record is gone). */
export interface AgreementRow { table: string; key: string; field: string; description: string; status: AgreementStatus; cleaned: string | null; current: string | null }
export interface AgreementField { table: string; field: string; description: string; matched: number; different: number; missing: number }
export interface Agreement {
  version_id: string; base_version_id: string | null; run_id: string; run_at: string | null;
  total: number; matched: number; different: number; missing: number; score: number | null;
  fields: AgreementField[]; rows: AgreementRow[]; rows_total: number;
}

/** GET /upload/roundtrip/{version}/agreement: how far a later run (the latest when `run` is unset) agrees with the uploaded clean file. */
export async function getAgreement(versionId: string, run?: string): Promise<Agreement> {
  if (fixtureActive()) return fixtureAgreement(versionId, run);
  const { data } = await uploadApiClient.get<Agreement>(`/api/v1/upload/roundtrip/${encodeURIComponent(versionId)}/agreement`, { params: run ? { run } : undefined });
  return data;
}

function fixtureAgreement(versionId: string, run?: string): Agreement {
  const fields: AgreementField[] = [
    { table: "MARA", field: "MEINS", description: "Base unit of measure", matched: 412, different: 6, missing: 2 },
    { table: "MARA", field: "BRGEW", description: "Gross weight", matched: 380, different: 31, missing: 9 },
    { table: "MARA", field: "MATKL", description: "Material group", matched: 401, different: 14, missing: 5 },
    { table: "MAKT", field: "MAKTX", description: "Material description", matched: 355, different: 52, missing: 13 },
  ];
  const rows: AgreementRow[] = fields.flatMap((f, i) =>
    [
      { status: "matched" as const, cleaned: ["EA", "12.500", "ZSPARE", "BRACKET MOUNTING LH"][i], current: ["EA", "12.500", "ZSPARE", "BRACKET MOUNTING LH"][i] },
      { status: "different" as const, cleaned: ["PC", "8.200", "ZENG", "SEAL KIT HYD 40MM"][i], current: ["EA", "0.000", "ZSPARE", "SEAL KIT"][i] },
      { status: "missing" as const, cleaned: ["KG", "3.100", "ZELEC", "FILTER OIL"][i], current: null },
    ].map((r, j) => ({ ...r, table: f.table, field: f.field, description: f.description, key: `000000000010${i}${j}00` })),
  );
  const sum = (k: "matched" | "different" | "missing") => fields.reduce((t, f) => t + f[k], 0);
  const total = sum("matched") + sum("different") + sum("missing");
  return { version_id: versionId, base_version_id: null, run_id: run ?? versionId, run_at: "2026-10-18T05:10:00Z", total, matched: sum("matched"), different: sum("different"), missing: sum("missing"), score: Math.round((sum("matched") / total) * 1000) / 10, fields, rows, rows_total: rows.length };
}

/** True when the API says no run was extracted after the clean file was uploaded. */
export const noLaterRun = (err: unknown): boolean => (detailOf(err) as Detail | null)?.error === "no_later_run";

/** POST /upload/match (upload): which SAP field each column of the file reads as, deterministic first, AI only for
 * the rest. Fixture mode answers with a fixed match. Null when the file has no header row to match. */
export async function matchFileColumns(file: File, module?: string): Promise<MatchResponse | null> {
  const { headers, rows } = await readHead(file);
  if (!headers.length) return null;
  if (fixtureActive()) return fixtureMatch(headers, module);
  return matchColumns(headers, rows, file.name, module);
}

export function fixtureMatch(headers: string[], module?: string): MatchResponse {
  const known: Record<string, string> = { "Record key": "MARA.MATNR", "Corrected value": "MARA.MATKL", Material: "MARA.MATNR", "Material group": "MARA.MATKL", "Base unit": "MARA.MEINS" };
  return {
    detected_module: module ?? "material_master", module_confidence: 0.92, module_label: "Material master",
    mappings: headers.map((h) => ({ source_column: h, target_field: known[h] ?? null, confidence: known[h] ? 1 : 0, is_required: h === "Record key" || h === "Material", match_type: known[h] ? "alias" : "unmatched" })),
    unmapped_required: headers.includes("Base unit") ? [] : ["MARA.MEINS"], available_modules: [],
  };
}
