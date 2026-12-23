import { t } from "@/lib/v2/i18n";

/** The rule id of a cleaning group, where the new normalisation proposals carry one: NORM_UOM, or NORM_DESC:<template id>:<version>. */
type G = { rule_name: string | null; kind: string; check_id?: string | null };
export const groupRule = (g: G): string => (g.check_id?.startsWith("NORM_") ? g.check_id : g.rule_name ?? g.kind);
export const isNorm = (g: G): boolean => groupRule(g).startsWith("NORM_");

/** "Description standard: {template name}" and "Unit of measure"; any other group keeps its own words. */
export function groupTitle(g: G, templateName: (id: string) => string | undefined): string {
  const r = groupRule(g);
  if (r.startsWith("NORM_UOM")) return t("Unit of measure");
  if (r.startsWith("NORM_DESC:")) return t("Description standard: {name}", { name: templateName(r.split(":")[1]) ?? t("a standard") });
  return g.rule_name ?? g.kind;
}
