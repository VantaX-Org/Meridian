import type { WorkGroup } from "@/lib/api/v2/work";
import { t } from "@/lib/v2/i18n";
import type { Lane, LaneCard } from "@/ui/kit";
import { fieldText } from "../shared";

/**
 * Rules over tolerance as Flowboard lanes by severity, critical first. Inside a lane the rule with the most failing
 * records leads. Picking a card filters the record grid; picking it again clears the filter.
 */
export function ruleLanes(groups: WorkGroup[], picked: string | null, onPick: (id: string | null) => void, decided: Map<string, number>): Lane[] {
  const card = (g: WorkGroup): LaneCard => {
    const done = decided.get(g.check_id) ?? 0;
    const pct = g.population ? Math.min(100, (g.records / g.population) * 100) : null;
    return {
      id: g.check_id,
      title: g.message ? `${g.check_id}, ${g.message}` : g.check_id,
      code: g.field ? { code: g.field, description: fieldText(g.field) } : undefined,
      value: { text: String(g.records), unit: t("records"), band: g.severity === "critical" ? "critical" : g.severity === "high" ? "warning" : undefined },
      badge: done ? { tone: "go", label: t("{n} decided", { n: done }) } : undefined,
      facts: [
        ...(pct !== null ? [t("{pct}% of the population", { pct: pct.toFixed(1) })] : []),
        t("{n} proposed", { n: g.proposed }),
      ],
      selected: picked === g.check_id,
      onSelect: () => onPick(picked === g.check_id ? null : g.check_id),
    };
  };
  const lane = (id: string, label: string, tone: Lane["tone"]): Lane => ({
    id, label, tone, cards: groups.filter((g) => g.severity === id).sort((a, b) => b.records - a.records).map(card),
  });
  return [
    lane("critical", t("Critical"), "stop"),
    lane("high", t("High"), "watch"),
    lane("medium", t("Medium"), "info"),
    lane("low", t("Low"), "neutral"),
  ];
}
