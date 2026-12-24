/** Attributes-from-text fixtures, shaped like api/routes/attributes.py (Wave 5 spec 9.3). The on-premises model is off, as it is by default. */
import type { AttrItem, AttrRun, AttrStatusResponse, Decision, ExtractSettings } from "../attributes";

export const NONE_ATTRIBUTES = Symbol("not an attributes path");
const nf = () => Object.assign(new Error("not_found"), { status: 404, response: { status: 404, data: { detail: "not_found" } } });
const ago = (d: number) => new Date(Date.now() - d * 86_400_000).toISOString();
const TEXT = "Hex bolt M12 x 60 mm, zinc plated, grade 8.8";
/** One found value: `span` is the place in `text` the value came from; span_text is that place, context_text the whole text. */
const item = (n: number, o: Partial<AttrItem> & { text?: string; span?: string }): AttrItem => {
  const { text = TEXT, span = "60 mm", ...rest } = o;
  const s = text.indexOf(span);
  return { id: `ai-${n}`, object_key: `MATNR=${String(200 + n).padStart(18, "0")}`, target_kind: "characteristic", target: "LENGTH", target_name: "Length", value: "60", unit: "MM", source: "MAKT.MAKTX", language: "EN", span_start: s, span_end: s + span.length, span_text: span, context_text: text, method: "number_unit", confidence: 0.9, confidence_basis: "prior", outcome: "proposed", existing_value: null, status: "open", ...rest };
};
let items: AttrItem[] = [];
let runs: AttrRun[] = [];
const freshSettings = (): ExtractSettings => ({ text_languages: ["E"], class_types: ["001"], defaults: { text_languages: ["E"], class_types: ["001"] } });
let extractSettings: ExtractSettings = freshSettings();
export const resetAttributesFixture = () => {
  extractSettings = freshSettings();
  items = [
    item(1, {}),
    item(2, { target: "GRADE", target_name: "Strength grade", value: "8.8", unit: null, span: "8.8", method: "allowed_value", confidence: 0.95, confidence_basis: "observed" }),
    item(3, { text: "Hex bolt M12 x 60 mm zinc, 50 mm shaft", span: "50 mm", value: "50", confidence: 0.6, method: "model_span", outcome: "review", existing_value: "60" }),
    item(4, { target_kind: "field", target: "MARA.BRGEW", target_name: "Gross weight", text: "Gross weight 1.2 kg per piece", span: "1.2 kg", value: "1.2", unit: "KG", outcome: "conflict", existing_value: "0.4" }),
  ];
  runs = [{ id: "ar-1", module: "material_master", version_id: "v-fixture-2", status: "done", model_kind: null, model_name: null, counts: { texts: 31_500, proposed: 2, review: 1, conflict: 1, ambiguous: 0, gaps: 1_204, by_method: { number_unit: 2, allowed_value: 1, model_span: 1 } },
    calibration: [{ target: "LENGTH", method: "number_unit", decisions: 41, accepted: 38, confidence: 0.9302, basis: "observed" }], error: null, created_at: ago(1), finished_at: ago(1) }];
};
resetAttributesFixture();
export const attributesStatusFixture: AttrStatusResponse = { enabled: true, model: { configured: false, kind: null, host: null, allowed: true, reason: null, reachable: null, model: null }, sources: [{ module: "material_master", sources: [{ id: "description", kind: "field", table: "MAKT", field: "MAKTX" }, { id: "mara_free_text", kind: "field", table: "MARA", fields: ["GROES", "WRKST", "NORMT"] }, { id: "upload", kind: "upload" }] }] };

export function attributesRead(path: string, params: Record<string, unknown> = {}): unknown {
  if (path === "/attributes/status") return attributesStatusFixture;
  if (path === "/attributes/extract-settings") return extractSettings;
  if (path === "/attributes/runs") return { items: runs.filter((r) => !params.module || r.module === params.module) };
  const run = /^\/attributes\/runs\/([^/]+)(\/items)?$/.exec(path);
  if (run) {
    const r = runs.find((x) => x.id === run[1]);
    if (!r) throw nf();
    if (!run[2]) return r;
    const rows = items.filter((i) => (!params.status || i.status === params.status) && (!params.target || i.target === params.target) && (!params.outcome || i.outcome === params.outcome));
    return { items: rows, next: null, total: rows.length };
  }
  const obj = /^\/attributes\/objects\/([^/]+)\/(.+)$/.exec(path);
  if (obj) return { items: items.filter((i) => i.object_key === decodeURIComponent(obj[2])) };
  return NONE_ATTRIBUTES;
}

export function attributesWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  if (method === "PUT" && path === "/attributes/extract-settings") {
    const b = body as { text_languages?: string[]; class_types?: string[] };
    const langs = b.text_languages ?? [], types = b.class_types ?? [];
    const bad = langs.find((x) => !/^[A-Za-z0-9]{1,2}$/.test(x)) ?? types.find((x) => !/^[A-Za-z0-9]{3}$/.test(x));
    if (bad !== undefined || langs.length > 10 || types.length > 10) throw Object.assign(new Error("invalid"), { response: { status: 422, data: { detail: `${bad ?? "The list"} is not a valid value` } } });
    extractSettings = { ...extractSettings, text_languages: langs, class_types: types };
    return extractSettings;
  }
  if (method === "POST" && path === "/attributes/runs") return { id: "ar-2", job_id: "job-attr" };
  if (method === "POST" && path === "/attributes/items/decide") {
    const d = body as unknown as Decision;
    const status = d.action === "accept" ? "accepted" : d.action === "correct" ? "corrected" : "rejected";
    items = items.map((i) => (i.id && d.ids.includes(i.id) ? { ...i, status } : i));
    return { updated: d.ids.length, skipped: [], batch_id: "B-attr-1" };
  }
  if (method === "POST" && /^\/attributes\/runs\/[^/]+\/accept-bulk$/.test(path)) return { accepted: items.filter((i) => i.outcome === "proposed" && i.status === "open").length, decided: items.filter((i) => i.outcome === "proposed" && i.status === "open").length, batch_id: "B-attr-2" };
  return NONE_ATTRIBUTES;
}
