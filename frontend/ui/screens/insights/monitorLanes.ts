import { t } from "@/lib/v2/i18n";
import type { ObjectMonitor } from "@/lib/api/v2/run-ops";
import type { Lane, LaneCard } from "@/ui/kit";
import { objectPath } from "@/ui/screens/object-tabs/TabFrame";
import { day, modText, n0 } from "./shared";

/**
 * Watched objects as Flowboard lanes by freshness: failed first (the run broke), then stale, due, fresh, and last the
 * objects no schedule runs (paused or manual). The card number is the count of rules newly failing since the baseline.
 */
export function monitorLanes(objects: ObjectMonitor[], href: (p: string) => string): Lane[] {
  const card = (o: ObjectMonitor): LaneCard => {
    const failing = o.drift?.newly_failing_rule_count ?? 0;
    return {
      id: `${o.system_id ?? "_"}/${o.module}`,
      title: modText(o.module),
      code: { code: o.module },
      value: { text: n0(failing), unit: t("Newly failing"), band: failing > 0 ? "critical" : "target" },
      badge: o.freshness === "paused" ? { tone: "neutral", label: t("Paused") } : o.freshness === "manual" ? { tone: "neutral", label: t("Manual") } : undefined,
      facts: [
        t("Last run {when}", { when: day(o.last_run_at) }),
        o.next_run_at ? t("Next run {when}", { when: day(o.next_run_at) }) : t("Not scheduled"),
        `${t("Recovered")}: ${n0(o.drift?.recovered_rule_count ?? 0)}`,
      ],
      action: { label: t("Open the object"), href: href(objectPath("_", o.module)) },
    };
  };
  const lane = (id: string, label: string, tone: Lane["tone"], keep: (o: ObjectMonitor) => boolean): Lane => ({ id, label, tone, cards: objects.filter(keep).map(card) });
  return [
    lane("failed", t("Failed"), "stop", (o) => o.freshness === "failed"),
    lane("stale", t("Stale"), "watch", (o) => o.freshness === "stale"),
    lane("due", t("Due"), "info", (o) => o.freshness === "due"),
    lane("fresh", t("Fresh"), "go", (o) => o.freshness === "fresh"),
    lane("off", t("Not scheduled"), "neutral", (o) => o.freshness === "paused" || o.freshness === "manual"),
  ];
}
