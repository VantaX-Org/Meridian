/**
 * Extension deltas fixture, shaped like api/services/extensions.py: one material extended to three plants where the
 * third plant breaks from the other two, a blank serial profile majority, a tie between two plants, and one customer
 * whose Namibian sales area breaks from its South African ones.
 * Any module other than material master or customer master is refused with 404, as the route refuses it.
 */
import type { ExtensionMatrix, Extensions } from "../extensions";

export const NONE_EXTENSIONS = Symbol("not an extensions path");

function refuse(detail: string, code = 404): never {
  throw Object.assign(new Error(detail), { status: code, response: { status: code, data: { detail } } });
}

const plant = (id: string, text: string) => ({ id, parts: [{ field: "WERKS", value: id, text, text_source: "T001W.NAME1" }] });
const cell = (value: string, value_text: string | null, outlier: boolean, majority: string | null) => ({ value, value_text, outlier, majority });

const MATERIAL_MATRIX: ExtensionMatrix = {
  table: "MARC",
  org_keys: ["WERKS"],
  org_units: [plant("1000", "Isando"), plant("2000", "Middelburg"), plant("3000", "Rustenburg")],
  fields: [
    {
      check_id: "MM1489", field: "MARC.XCHPF", field_text: "Batch management requirement indicator", majority: "X", majority_text: null,
      cells: { "1000": cell("X", null, false, "X"), "2000": cell("X", null, false, "X"), "3000": cell("", null, true, "X") },
    },
    {
      check_id: "MM1490", field: "MARC.SERNP", field_text: "Serial number profile", majority: "", majority_text: null,
      cells: { "1000": cell("", null, false, ""), "2000": cell("", null, false, ""), "3000": cell("ZSER", null, true, "") },
    },
    {
      // must_match within one country: the two South African plants disagree and neither holds a majority
      check_id: "MM1491", field: "MARC.STAWN", field_text: "Commodity code / import code number for foreign trade", majority: null, majority_text: null,
      cells: { "1000": cell("84212300", null, true, null), "2000": cell("84212900", null, true, null) },
    },
  ],
};

const MATERIAL: Omit<Extensions, "version_id" | "record"> = {
  module: "material_master",
  summary: [
    { check_id: "MM1489", field: "MARC.XCHPF", field_text: "Batch management requirement indicator", table: "MARC", mode: "majority", severity: "medium", evaluated: true, records_compared: 412, records_with_delta: 9, extensions_flagged: 11 },
    { check_id: "MM1491", field: "MARC.STAWN", field_text: "Commodity code / import code number for foreign trade", table: "MARC", mode: "must_match", severity: "medium", evaluated: true, records_compared: 377, records_with_delta: 3, extensions_flagged: 7 },
    { check_id: "MM1490", field: "MARC.SERNP", field_text: "Serial number profile", table: "MARC", mode: "majority", severity: "medium", evaluated: true, records_compared: 412, records_with_delta: 4, extensions_flagged: 4 },
    { check_id: "MM1494", field: "MBEW.BKLAS", field_text: "Valuation class", table: "MBEW", mode: "majority", severity: "medium", evaluated: true, records_compared: 388, records_with_delta: 0, extensions_flagged: 0 },
    { check_id: "MM1497", field: "MVKE.KTGRM", evaluated: false },
  ],
  records_with_delta: 2,
  records: [
    { record: "000000000010004711", record_text: "Hydraulic filter element", fields_with_delta: 3, fields: ["MARC.SERNP", "MARC.STAWN", "MARC.XCHPF"], extensions_flagged: 4 },
    { record: "000000000010004802", record_text: "Track roller seal kit", fields_with_delta: 1, fields: ["MARC.XCHPF"], extensions_flagged: 1 },
  ],
};

// sales organisations are named through their company code (TVKO.BUKRS); channel and division texts are not extracted
const area = (vkorg: string, company: string, vtweg: string) => ({
  id: `${vkorg}/${vtweg}/00`,
  parts: [
    { field: "VKORG", value: vkorg, text: company, text_source: "TVKO.BUKRS > T001.BUTXT" },
    { field: "VTWEG", value: vtweg, text: null, text_source: null },
    { field: "SPART", value: "00", text: null, text_source: null },
  ],
});

const CUSTOMER_MATRIX: ExtensionMatrix = {
  table: "KNVV",
  org_keys: ["VKORG", "VTWEG", "SPART"],
  org_units: [area("1000", "Equipment South Africa", "10"), area("1000", "Equipment South Africa", "20"), area("2000", "Equipment Namibia", "10")],
  fields: [
    {
      check_id: "SDCM1257", field: "KNVV.ZTERM", field_text: "Terms of payment key", majority: "Z030", majority_text: null,
      cells: {
        "1000/10/00": cell("Z030", null, false, "Z030"),
        "1000/20/00": cell("Z030", null, false, "Z030"),
        "2000/10/00": cell("Z090", null, true, "Z030"),
      },
    },
  ],
};

const CUSTOMER: Omit<Extensions, "version_id" | "record"> = {
  module: "sd_customer_master",
  summary: [
    { check_id: "SDCM1257", field: "KNVV.ZTERM", field_text: "Terms of payment key", table: "KNVV", mode: "majority", severity: "medium", evaluated: true, records_compared: 120, records_with_delta: 1, extensions_flagged: 1 },
  ],
  records_with_delta: 1,
  records: [{ record: "0000100234", record_text: "Mining Contractors Ltd", fields_with_delta: 1, fields: ["KNVV.ZTERM"], extensions_flagged: 1 }],
};

export function extensionsRead(path: string, params: Record<string, unknown>): Extensions | typeof NONE_EXTENSIONS {
  const m = path.match(/^\/objects\/([a-z0-9_]+)\/extensions$/);
  if (!m) return NONE_EXTENSIONS;
  const base = m[1] === "material_master" ? MATERIAL : m[1] === "sd_customer_master" ? CUSTOMER : null;
  if (!base) refuse("extension deltas cover material master and customer master only");
  const record = typeof params.record === "string" ? params.record.trim() : "";
  const matrix = m[1] === "material_master" ? MATERIAL_MATRIX : CUSTOMER_MATRIX;
  const row = base.records.find((r) => r.record === record);
  return {
    ...base,
    version_id: String(params.run ?? ""),
    record: record ? { record, record_text: row?.record_text ?? null, matrices: row ? [matrix] : [] } : null,
  };
}
