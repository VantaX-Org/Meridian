/** Normalisation client (api/routes/normalisation.py, prefix /api/v1; spec W2 section 11.3): description words, standards and units. */
import { v2Get, v2Send } from "./client";

export type TermKind = "synonym" | "abbreviation" | "noun" | "unit" | "stopword";
export type TermStatus = "proposed" | "active" | "rejected" | "retired";
export type TemplateState = "draft" | "in_review" | "active" | "retired";
export type PartSource = "token" | "MARA.GROES" | "MARA.NORMT" | "MARA.WRKST" | "MARA.MFRPN" | "T023T.WGBEZ";

export interface Term {
  id: string; kind: TermKind; language: string; material_type: string; term: string; preferred: string | null; status: TermStatus;
  origin: "seed" | "steward" | "learned"; support: number; against: number; conflict: boolean; impact_n: number | null;
  proposed_by_label: string | null; decided_by_label: string | null; decided_at: string | null;
}
export interface UnitRow { code: string; text?: string | null; dimension?: string | null; iso_code?: string | null; primary?: boolean; external?: string[] }
/** Built-in units carry only a code and no dimensions; a system's own table carries all of it. */
export interface Units { source: "system" | "built_in"; units: UnitRow[]; dimensions: { dimension: string; role: string | null; units: number }[]; languages: string[]; synonyms: Term[] }
export interface TermList { items: Term[]; next: string | null; proposed: number }
export interface TermBody { kind: TermKind; language: string; material_type?: string; term: string; preferred?: string }
export interface TemplatePart { part: "noun" | "modifier" | "attribute" | "literal"; source: PartSource; required: boolean; unit?: boolean }
export interface TemplateBody { parts: TemplatePart[]; separator: string; case: "upper" | "title" | "as_is"; abbreviate: boolean; max_len: number }
export interface Template { id: string; name: string; material_type: string; material_group: string | null; language: string; version: number; state: TemplateState; body: TemplateBody; note: string | null; created_by_label: string | null; approved_by_label: string | null; approved_at: string | null }
export interface TemplateInput { name: string; material_type: string; material_group?: string; language: string; body: TemplateBody }
export interface PreviewItem { record_key: string; before: string; after: string | null; status: string; dropped: string[]; unknown: string[] }
export interface Preview { items: PreviewItem[]; conforming: number; total_sampled: number }
export interface MaterialTypeConformance { total: number; conforming: number; proposals: number; too_long: number; no_template: number; unknown: Record<string, number> }
export interface UnitConformance { total: number; normalised: number; ambiguous: number; invalid: number; wrong_dimension: number; conversion_mismatch: number }
export interface Conformance { version_id: string; object_type: string; created_at: string; summary: { material_types: Record<string, MaterialTypeConformance>; units: Record<string, UnitConformance> } }
export interface DecideResult { updated: number; skipped: { id: string; reason: string }[] }

const seg = (v: string) => encodeURIComponent(v);

export const getUnits = (systemId?: string): Promise<Units> => v2Get("/normalisation/units", { system_id: systemId });
export const getTerms = (q: { kind?: TermKind; status?: TermStatus; language?: string; q?: string; limit?: number; after?: string } = {}): Promise<TermList> => v2Get("/normalisation/terms", { ...q });
export const proposeTerm = (b: TermBody): Promise<Term> => v2Send("POST", "/normalisation/terms", b);
export const decideTerms = (ids: string[], decision: "activate" | "reject" | "retire"): Promise<DecideResult> => v2Send("POST", "/normalisation/terms/decide", { ids, decision });
export const getTemplates = (state?: TemplateState): Promise<{ items: Template[] }> => v2Get("/normalisation/templates", { state });
/** Creates a draft (no id) or edits one (with id; draft only). */
export const saveTemplate = (b: TemplateInput, id?: string, note?: string): Promise<Template> =>
  id ? v2Send("PUT", `/normalisation/templates/${seg(id)}`, { name: b.name, body: b.body, note }) : v2Send("POST", "/normalisation/templates", b);
export const transitionTemplate = (id: string, to: "in_review" | "active" | "retired"): Promise<Template> => v2Send("POST", `/normalisation/templates/${seg(id)}/transition`, { to });
export const previewTemplate = (b: { body: TemplateBody; material_type: string; language: string; version_id?: string; sample: number }): Promise<Preview> => v2Send("POST", "/normalisation/templates/preview", b);
export const getConformance = (objectType: string, versionId?: string): Promise<Conformance> => v2Get("/normalisation/conformance", { object_type: objectType, version_id: versionId });
