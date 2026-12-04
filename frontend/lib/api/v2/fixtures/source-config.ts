/**
 * Source config fixture, shaped like GET /objects/{module}/source-config (api/routes/objects.py). Fixture data:
 * the standard fields are real SAP fields, the ZZ fields and the ZAMARA append stand for a customer's own
 * configuration as a live DDIC read returns it (DFIES-PRECFIELD, DD02L TABCLASS).
 */
import type { SourceConfig, SourceField } from "../source-config";

export const NONE_SOURCE_CONFIG = Symbol("not a source config path");

const PATH = /^\/objects\/([^/]+)\/source-config$/;
const BUNDLE_ABSENT = "absent: the bundled dictionary has no DD03L .INCLUDE/.APPEND rows; read the live DDIC";

const FIELDS: SourceField[] = [
  {
    table: "MARA", field: "ZZPARTCLASS", label: "Part class", data_element: "ZZ_PARTCLASS", domain: "ZZ_PARTCLASS", type: "CHAR", length: 2,
    check_table: null, values: { A: "Fast mover", B: "Slow mover", C: "Insurance spare" }, picklist: null, provenance: "live", source: "DDIF_FIELDINFO_GET",
    field_status: {}, include: "ZAMARA", include_basis: "DDIF_FIELDINFO_GET DFIES-PRECFIELD",
    rows: 4120, filled: 3305, fill_rate: 0.8022, distinct: 3, used_by: { MTART: { ERSA: 2190, FERT: 1003, HALB: 112 } },
  },
  {
    table: "MARA", field: "ZZORIGPLANT", label: "Originating plant", data_element: "WERKS_D", domain: "WERKS", type: "CHAR", length: 4,
    check_table: "T001W", values: {}, picklist: null, provenance: "live", source: "DDIF_FIELDINFO_GET",
    field_status: {}, include: "ZAMARA", include_basis: "DDIF_FIELDINFO_GET DFIES-PRECFIELD",
    rows: 4120, filled: 412, fill_rate: 0.1, distinct: 4, used_by: { MTART: { FERT: 401, HALB: 11 } },
  },
];

const BODY = (module: string, run: string): SourceConfig => ({
  module, run_id: run, extracted: true, fields: FIELDS.map((f) => ({ ...f })), custom_tables: ["ZMERIDIAN_PAYRT"],
  undeclared_columns: { MARA: ["ZZOLDMATNR"] }, absent_tables: [],
  unfed_mandatory: { "MARA.MBRSH": "Industry sector is required to create a material" },
  structures: { MARA: [{ name: "ZAMARA", row: ".APPEND", tabclass: "APPEND" }], MAKT: BUNDLE_ABSENT },
});

export function sourceConfigRead(path: string, params: Record<string, unknown>): unknown {
  const m = PATH.exec(path);
  if (!m) return NONE_SOURCE_CONFIG;
  const module = decodeURIComponent(m[1]);
  const run = typeof params.run === "string" ? params.run : "fixture-run";
  if (module === "material_master") return BODY(module, run);
  // Every other object: nothing customer-specific, the clean case.
  return { module, run_id: run, extracted: true, fields: [], custom_tables: [], undeclared_columns: {}, absent_tables: [], unfed_mandatory: {}, structures: {} } satisfies SourceConfig;
}
