import { t } from "@/lib/v2/i18n";
import { whole } from "@/lib/v2/format";
import { moduleText } from "@/lib/v2/labels";
import type { RunChange } from "@/lib/api/v2/work-analytics";
import type { Lane, LaneCard } from "@/ui/kit";
import { objectPath } from "@/ui/screens/object-tabs/TabFrame";

type Obj = RunChange["objects"][number];

/**
 * The change since the last run as lanes: objects with new failures first, then objects still failing with nothing
 * new, then objects where everything that failed is fixed. The card number is what still fails.
 */
export function workAnalyticsLanes(objects: Obj[], href: (p: string) => string): Lane[] {
  const card = (o: Obj): LaneCard => ({
    id: o.module,
    title: moduleText(o.module),
    code: { code: o.module, description: moduleText(o.module) },
    value: { text: whole(o.still_failing), unit: t("Still failing"), band: o.new > 0 ? "critical" : o.still_failing > 0 ? "warning" : "target" },
    facts: [`${t("New")}: ${whole(o.new)}`, `${t("Fixed")}: ${whole(o.fixed)}`, `${t("Rules newly failing")}: ${whole(o.rules.newly_failing_total)}`],
    action: { label: t("Fix this object"), href: href(objectPath("_", o.module, "fixes")) },
  });
  const sorted = [...objects].sort((a, b) => b.still_failing - a.still_failing);
  const lane = (id: string, label: string, tone: Lane["tone"], keep: (o: Obj) => boolean): Lane => ({ id, label, tone, cards: sorted.filter(keep).map(card) });
  return [
    lane("new", t("New failures"), "stop", (o) => o.new > 0),
    lane("still", t("Still failing"), "watch", (o) => o.new === 0 && o.still_failing > 0),
    lane("clear", t("All fixed"), "go", (o) => o.new === 0 && o.still_failing === 0),
  ];
}
