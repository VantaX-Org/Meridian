import type { CollisionClass, Evidence, KeyObjectId, MappingRule, Override, OverrideAction, RangeState, Collision, ScenarioKind, Strategy } from "@/lib/api/v2/key-forecast";
import { t } from "@/lib/v2/i18n";

export const OBJECTS: KeyObjectId[] = ["material", "customer", "vendor", "business_partner"];
export const objectName = (o: string): string => (o === "material" ? t("Material") : o === "customer" ? t("Customer") : o === "vendor" ? t("Vendor") : o === "business_partner" ? t("Business partner") : o);
export const kindName = (k: ScenarioKind): string => (k === "system" ? t("Systems") : k === "company_code" ? t("Company codes") : t("Plants"));
export const classWords = (c: CollisionClass): string => (c === "free" ? t("Free") : c === "same_object" ? t("Same object") : c === "different_object" ? t("Different object under one number") : t("Same object under another number"));

export const rangeWords = (s: RangeState): string =>
  ({ fits_external: t("Fits an external range"), in_internal_issued: t("Already issued by the target"), in_internal_ahead: t("Free now, the target counter will reach it"), outside_all: t("Outside every range"), unchecked_by_config: t("Not checked against ranges"), unresolved: t("Range not resolved") } as Record<RangeState, string>)[s];

export function whyWords(c: Pick<Collision, "evidence" | "fields_compared" | "fields_equal" | "score">): string {
  const e: Evidence = c.evidence;
  return e === "golden_cluster" ? t("Same golden record")
    : e === "match_score" ? t("Matched above the merge threshold")
    : e === "pair_constraint" ? t("Marked as different by a steward")
    : e === "fuzzy_score" ? (c.score === null || c.score === undefined ? t("Matched by score") : t("Match score {score}", { score: String(Math.round(c.score * 100) / 100) }))
    : e === "identity_fields" ? t("{a} of {b} identity fields equal", { a: c.fields_equal ?? 0, b: c.fields_compared ?? 0 })
    : t("Not enough fields to compare");
}

export function strategyWords(s: Strategy | null, params: Record<string, unknown> = {}): string {
  if (s === null) return t("No room: extend the range in SAP");
  return s === "keep" ? t("Keep the numbers")
    : s === "offset" ? t("Shift by {offset}", { offset: String(params.offset ?? "") })
    : s === "external_range" ? t("Move into external range {range}", { range: String(params.range ?? "") })
    : t("New numbers from range {range}", { range: String(params.range ?? "") });
}
export const ruleWords = (r: MappingRule): string => strategyWords(r.strategy, r.params);
export const actionWords = (a: OverrideAction): string => (a === "map_to_existing" ? t("Map to an existing number") : a === "new_number" ? t("Give a new number") : a === "keep" ? t("Keep") : t("Leave out"));
export const overrideLine = (o: Pick<Override, "action" | "target_key">): string => (o.action === "map_to_existing" || o.action === "new_number" ? `${actionWords(o.action)}: ${o.target_key ?? ""}` : actionWords(o.action));

export const violationWords = (code: string, n: number): string =>
  ({
    two_sources_one_target: t("{n, plural, one {# target number is used by two sources} other {# target numbers are used by two sources}}", { n }),
    target_exists: t("{n, plural, one {# new number already exists in the target} other {# new numbers already exist in the target}}", { n }),
    key_too_long: t("{n, plural, one {# new number is longer than the field} other {# new numbers are longer than the field}}", { n }),
    target_in_internal_ahead: t("{n, plural, one {# new number sits in a range the target counter will reach} other {# new numbers sit in a range the target counter will reach}}", { n }),
    decision_missing: t("{n, plural, one {# record needs a decision} other {# records need a decision}}", { n }),
    group_without_rule: t("{n, plural, one {# group has no confirmed rule} other {# groups have no confirmed rule}}", { n }),
  } as Record<string, string>)[code] ?? `${code}: ${n}`;
