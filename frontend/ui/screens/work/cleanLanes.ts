import { t } from "@/lib/v2/i18n";
import type { LandscapeCell, LandscapeObject } from "@/lib/api/v2/types";
import { systemForModule } from "@/lib/v2/score";
import type { Lane, LaneCard } from "@/ui/kit";
import { objectPath } from "@/ui/screens/object-tabs/TabFrame";
import { compactCount, score } from "../object/format";

/**
 * Objects as Flowboard lanes by the 70 and 85 gates of their shown score: under 70 first (clean these), then between
 * the gates, then at or over 85, and last the objects no run has scored. Each object reads the cell of the system
 * that holds most of its records, the same cell the clean cycle below uses.
 */
export function cleanLanes(objects: LandscapeObject[], systems: { id: string }[], cells: LandscapeCell[], href: (p: string) => string): Lane[] {
  const rows = objects.map((o) => {
    const sys = systemForModule(systems, cells, o.module);
    return { o, cell: cells.find((c) => c.module === o.module && c.system_id === sys?.id) };
  });
  const card = ({ o, cell }: (typeof rows)[number]): LaneCard => {
    const s = cell?.score ?? null;
    return {
      id: o.module,
      title: o.label,
      code: { code: o.module, description: o.label },
      value: s === null ? undefined : { text: score(s), unit: t("DQS"), band: s >= 85 ? "target" : s >= 70 ? "warning" : "critical" },
      badge: cell?.capped ? { tone: "watch", label: t("Capped") } : undefined,
      facts: cell ? [
        `${t("Critical rules over tolerance")}: ${cell.breaches.length}`,
        ...(cell.records_checked != null ? [t("{n} records checked", { n: compactCount(cell.records_checked) })] : []),
      ] : [t("No run yet")],
      action: { label: t("Fix this object"), href: href(objectPath("_", o.module, "fixes")) },
    };
  };
  const lane = (id: string, label: string, tone: Lane["tone"], keep: (s: number | null) => boolean): Lane =>
    ({ id, label, tone, cards: rows.filter((r) => keep(r.cell?.score ?? null)).map(card) });
  return [
    lane("under70", t("Under 70"), "stop", (s) => s !== null && s < 70),
    lane("gates", t("70 to 85"), "watch", (s) => s !== null && s >= 70 && s < 85),
    lane("over85", t("85 and over"), "go", (s) => s !== null && s >= 85),
    lane("none", t("Not scored"), "neutral", (s) => s === null),
  ];
}
