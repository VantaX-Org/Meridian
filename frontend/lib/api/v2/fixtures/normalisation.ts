/** Normalisation fixtures, shaped like api/routes/normalisation.py. Deciding a word or moving a standard changes the fixture. */
import type { Conformance, Preview, Template, TemplateBody, Term, Units } from "../normalisation";

export const NONE_NORMALISATION = Symbol("not a normalisation path");

const ago = (days: number) => new Date(Date.now() - days * 86_400_000).toISOString();
const term = (id: string, o: Partial<Term>): Term => ({ id, kind: "synonym", language: "E", material_type: "ROH", term: "stainless steel", preferred: "SS", status: "proposed", origin: "learned", support: 7, against: 1, conflict: false, impact_n: 142, proposed_by_label: "system", decided_by_label: null, decided_at: null, ...o });
const seedTerms = (): Term[] => [
  term("nt-1", {}),
  term("nt-2", { kind: "abbreviation", term: "galvanised", preferred: "GALV", status: "active", origin: "seed", support: 0, against: 0, impact_n: null, proposed_by_label: null, decided_by_label: "Aisha Dlamini", decided_at: ago(30) }),
  term("nt-3", { term: "stainless", preferred: "STNLS", conflict: true, support: 3, against: 3, impact_n: 60 }),
  term("nt-4", { kind: "unit", language: "E", material_type: "", term: "each", preferred: "EA", origin: "steward", proposed_by_label: "Pieter Naidoo", support: 0, against: 0, impact_n: 880 }),
  term("nt-5", { kind: "noun", term: "bolt", preferred: "BOLT", status: "active", origin: "steward", proposed_by_label: "Pieter Naidoo", decided_by_label: "Aisha Dlamini", decided_at: ago(12), impact_n: null }),
];
const BODY: TemplateBody = { parts: [{ part: "noun", source: "token", required: true }, { part: "modifier", source: "token", required: false }, { part: "attribute", source: "MARA.GROES", required: false }], separator: " ", case: "upper", abbreviate: true, max_len: 40 };
const tpl = (id: string, o: Partial<Template>): Template => ({ id, name: "Raw material standard", material_type: "ROH", material_group: null, language: "E", version: 1, state: "active", body: BODY, note: null, created_by_label: "Pieter Naidoo", approved_by_label: "Aisha Dlamini", approved_at: ago(14), ...o });
const seedTemplates = (): Template[] => [tpl("nd-1", {}), tpl("nd-2", { name: "Finished goods standard", material_type: "FERT", version: 2, state: "draft", approved_by_label: null, approved_at: null })];
let terms = seedTerms();
let templates = seedTemplates();
export const resetNormalisationFixture = () => { terms = seedTerms(); templates = seedTemplates(); };

const UNITS: Units = { source: "system", units: [{ code: "EA", text: "Each", dimension: "AAAADL" }, { code: "KG", text: "Kilogram", dimension: "MASS" }, { code: "M", text: "Metre", dimension: "LENGTH" }], dimensions: [{ dimension: "AAAADL", role: "count", units: 1 }, { dimension: "MASS", role: "mass", units: 1 }, { dimension: "LENGTH", role: "length", units: 1 }], languages: ["E", "D"], synonyms: [] };
const PREVIEW: Preview = {
  items: [
    { record_key: "MATNR=100331", before: "Bolt hex galvanised M8 x 40 class 8.8 zinc plated", after: "BOLT HEX GALV M8X40 8.8", status: "shortened", dropped: ["zinc plated"], unknown: [] },
    { record_key: "MATNR=100332", before: "BOLT HEX M10", after: "BOLT HEX M10", status: "conforms", dropped: [], unknown: [] },
    { record_key: "MATNR=100333", before: "washer flat zzx", after: "WASHER FLAT", status: "normalised", dropped: [], unknown: ["zzx"] },
  ],
  conforming: 1, total_sampled: 3,
};
const CONF: Conformance = { version_id: "a1b2c3d4-0003-4000-8000-000000000003", object_type: "material", created_at: ago(1), summary: { material_types: { ROH: { total: 1200, conforming: 744, proposals: 300, too_long: 20, no_template: 0, unknown: { zzx: 12 } } }, units: { MEINS: { total: 1200, normalised: 1100, ambiguous: 12, invalid: 3, wrong_dimension: 0, conversion_mismatch: 0 } } } };

export function normalisationRead(path: string, params: Record<string, unknown> = {}): unknown {
  if (path === "/normalisation/units") return String(params.system_id ?? "") === "none" ? { ...UNITS, source: "built_in" } : { ...UNITS, synonyms: terms.filter((x) => x.kind === "unit") };
  if (path === "/normalisation/terms") {
    const items = terms.filter((x) => (!params.kind || x.kind === params.kind) && (!params.status || x.status === params.status) && (!params.q || x.term.includes(String(params.q))));
    return { items, next: null, proposed: terms.filter((x) => x.status === "proposed").length };
  }
  if (path === "/normalisation/templates") return { items: templates.filter((x) => !params.state || x.state === params.state) };
  if (path === "/normalisation/conformance") { if (String(params.object_type) !== "material") throw Object.assign(new Error("not_found"), { status: 404, response: { status: 404, data: { detail: "not_found" } } }); return CONF; }
  return NONE_NORMALISATION;
}

export function normalisationWrite(method: string, path: string, body: Record<string, unknown>): unknown {
  if (method === "POST" && path === "/normalisation/terms") {
    const t = term(`nt-${terms.length + 1}`, { ...(body as Partial<Term>), status: "proposed", origin: "steward", support: 0, against: 0, impact_n: null, proposed_by_label: "Demo steward" });
    terms = [...terms, t];
    return t;
  }
  if (method === "POST" && path === "/normalisation/terms/decide") {
    const ids = new Set((body.ids as string[]) ?? []);
    const status = body.decision === "activate" ? "active" : body.decision === "reject" ? "rejected" : "retired";
    let updated = 0;
    const skipped: { id: string; reason: string }[] = [];
    terms = terms.map((x) => {
      if (!ids.has(x.id)) return x;
      if (x.conflict && body.decision === "activate") { skipped.push({ id: x.id, reason: "conflict" }); return x; }
      updated += 1;
      return { ...x, status, decided_by_label: "Aisha Dlamini", decided_at: new Date().toISOString() } as Term;
    });
    return { updated, skipped };
  }
  if (method === "POST" && path === "/normalisation/templates") {
    const t = tpl(`nd-${templates.length + 1}`, { name: String(body.name), material_type: String(body.material_type), language: String(body.language), body: body.body as TemplateBody, state: "draft", approved_by_label: null, approved_at: null });
    templates = [...templates, t];
    return t;
  }
  if (method === "POST" && path === "/normalisation/templates/preview") return PREVIEW;
  const one = /^\/normalisation\/templates\/([^/]+)(\/transition)?$/.exec(path);
  if (one) {
    const cur = templates.find((x) => x.id === decodeURIComponent(one[1]));
    if (!cur) throw Object.assign(new Error("not_found"), { status: 404 });
    const next = one[2] ? { ...cur, state: body.to as Template["state"], approved_by_label: body.to === "active" ? "Aisha Dlamini" : cur.approved_by_label } : { ...cur, ...(body as Partial<Template>) };
    templates = templates.map((x) => (x === cur ? next : x));
    return next;
  }
  if (method === "POST" && path === "/normalisation/learn") return { job_id: "job-learn" };
  return NONE_NORMALISATION;
}
