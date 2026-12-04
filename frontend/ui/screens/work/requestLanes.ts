import { t } from "@/lib/v2/i18n";
import { whole } from "@/lib/v2/format";
import { moduleText } from "@/lib/v2/labels";
import type { RequestSummary } from "@/lib/api/v2/data-requests";
import type { Lane, LaneCard } from "@/ui/kit";
import { day } from "./shared";

/**
 * Data requests as lanes by status: open (values still to supply), submitted (waiting for approval) and approved.
 * Picking a card opens the request beside the board, as picking a table row does.
 */
export function requestLanes(rows: RequestSummary[], picked: string | null, onPick: (id: string) => void): Lane[] {
  const card = (r: RequestSummary): LaneCard => ({
    id: r.id,
    title: r.note || moduleText(r.module),
    code: { code: r.module, description: moduleText(r.module) },
    value: { text: `${whole(r.open)} / ${whole(r.total)}`, unit: t("Open"), band: r.status === "approved" ? "target" : r.rejected > 0 ? "critical" : r.open > 0 ? "warning" : "target" },
    badge: r.rejected > 0 ? { tone: "stop", label: t("{n} rejected", { n: r.rejected }) } : undefined,
    facts: [`${t("Asked of")}: ${r.owner_name ?? r.owner_id}`, `${t("Due")}: ${day(r.due_date)}`],
    onSelect: () => onPick(r.id),
    selected: picked === r.id,
  });
  const lane = (id: RequestSummary["status"], label: string, tone: Lane["tone"]): Lane => ({ id, label, tone, cards: rows.filter((r) => r.status === id).map(card) });
  return [lane("open", t("Open"), "watch"), lane("submitted", t("Submitted"), "info"), lane("approved", t("Approved"), "go")];
}
