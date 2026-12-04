import { t } from "@/lib/v2/i18n";
import type { LoadObject } from "@/lib/api/v2/load-plan";
import type { Lane } from "@/ui/kit";
import { humanize } from "./common";

/**
 * The load plan as Flowboard lanes: blocked first (what to act on), then not checked, then ready to load. Cards keep
 * the load order inside each lane, name the anchor table with its text, and say what each object waits for.
 */
export function loadLanes(objects: LoadObject[], href: (p: string) => string): Lane[] {
  const sorted = [...objects].sort((a, b) => a.step - b.step);
  const byModule = new Map(sorted.map((o) => [o.module, o.label || humanize(o.module)]));
  const card = (o: LoadObject) => ({
    id: o.module,
    title: o.label || humanize(o.module),
    code: { code: o.anchor, description: o.anchor_text || undefined },
    value: { text: t("Step {n}", { n: o.step }) },
    facts: [
      ...(o.blocking ? [`${t("Blocking findings")}: ${o.blocking}`] : []),
      ...(o.blocked_by.length ? [`${t("Waits for")}: ${o.blocked_by.map((m) => byModule.get(m) ?? humanize(m)).join(", ")}`] : []),
      ...(o.prerequisites.length ? [`${t("Configuration tables")}: ${o.prerequisites.length}`] : []),
    ],
    action: o.run_id ? { label: t("Open the run"), href: href(`/load/runs/${o.run_id}`) } : undefined,
  });
  return [
    { id: "no_go", label: t("Blocked"), tone: "stop", cards: sorted.filter((o) => o.status === "no_go").map(card) },
    { id: "not_run", label: t("Not checked yet"), tone: "neutral", cards: sorted.filter((o) => o.status === "not_run").map(card) },
    { id: "go", label: t("Ready to load"), tone: "go", cards: sorted.filter((o) => o.status === "go").map(card) },
  ];
}
