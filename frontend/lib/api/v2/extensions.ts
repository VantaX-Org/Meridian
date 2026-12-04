/**
 * Extension deltas of a run (api/routes/objects.py, api/services/extensions.py): GET /objects/{module}/extensions?run=&record=
 * compares each extension_delta rule's field across a record's plant, company code or sales area extensions. Material
 * master and customer master only; any other module is refused with 404, a run without a dataset with 409.
 */
import { v2Get } from "./client";

export interface ExtensionSummary {
  check_id: string;
  field: string;
  evaluated: boolean;
  field_text?: string | null;
  table?: string;
  mode?: "must_match" | "majority";
  severity?: string;
  records_compared?: number;
  records_with_delta?: number;
  extensions_flagged?: number;
}

export interface ExtensionRecordRow {
  record: string;
  record_text: string | null;
  fields_with_delta: number;
  fields: string[];
  extensions_flagged: number;
}

export interface OrgPart { field: string; value: string; text: string | null; text_source: string | null }
export interface OrgUnit { id: string; parts: OrgPart[] }
/** One extension's value; "" is a blank value. majority is the value this extension was compared against (null: a tie). */
export interface ExtensionCell { value: string; value_text: string | null; outlier: boolean; majority: string | null }
export interface MatrixField {
  check_id: string;
  field: string;
  field_text: string | null;
  /** One majority shared by every cell; null when cells differ or tie. "": the majority is blank. */
  majority: string | null;
  majority_text: string | null;
  cells: Record<string, ExtensionCell>;
}
export interface ExtensionMatrix { table: string; org_keys: string[]; org_units: OrgUnit[]; fields: MatrixField[] }

export interface Extensions {
  module: string;
  version_id: string;
  summary: ExtensionSummary[];
  records_with_delta: number;
  records: ExtensionRecordRow[];
  record: { record: string; record_text: string | null; matrices: ExtensionMatrix[] } | null;
}

export const EXTENSION_MODULES = ["material_master", "sd_customer_master"];

export function getExtensions(module: string, run: string, record?: string | null): Promise<Extensions> {
  return v2Get<Extensions>(`/objects/${module}/extensions`, { run, ...(record ? { record } : {}) });
}
