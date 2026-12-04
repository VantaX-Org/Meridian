/**
 * The object's customer configuration as the source states it (api/routes/objects.py, checks/source_config.py):
 * GET /objects/{module}/source-config?run= gives every customer field with its DDIC meaning, fill rate and the
 * slices that use it, the customer tables, extracted columns the dictionary does not know, and target-mandatory
 * fields no source field feeds.
 */
import { v2Get } from "./client";

export interface IncludeRow {
  /** The .INCLUDE/.APPEND structure name (DFIES-PRECFIELD). */
  name: string;
  row: string;
  /** DD02L-TABCLASS of the structure: INTTAB, APPEND. */
  tabclass: string | null;
}

export interface SourceField {
  table: string;
  field: string;
  label: string | null;
  data_element: string | null;
  domain: string | null;
  type: string | null;
  length: number | null;
  check_table: string | null;
  /** DDIC fixed values, code to text. */
  values: Record<string, string>;
  picklist: string | null;
  /** "live" when read from the connected DDIC, else the bundle it came from. */
  provenance: string;
  source: string | null;
  /** {where the group came from: {group: required|suppressed}} */
  field_status: Record<string, Record<string, string>>;
  include: string | null;
  include_basis: string;
  extracted?: boolean;
  rows?: number;
  filled?: number;
  /** 0 to 1. */
  fill_rate?: number;
  distinct?: number;
  /** {group column: {value: rows}} */
  used_by?: Record<string, Record<string, number>>;
}

export interface SourceConfig {
  module: string;
  run_id: string;
  extracted: boolean;
  fields: SourceField[];
  custom_tables: string[];
  undeclared_columns: Record<string, string[]>;
  absent_tables: string[];
  /** {target TABLE.FIELD: reason} */
  unfed_mandatory: Record<string, string>;
  /** {table: include rows} or an "absent: ..." basis when the dictionary carries none. */
  structures: Record<string, IncludeRow[] | string>;
}

export const getSourceConfig = (module: string, run?: string | null) =>
  v2Get<SourceConfig>(`/objects/${module}/source-config`, run ? { run } : {});
