"use client";

import { useLiveRuns } from "@/lib/api/next/live-runs";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { formatDuration } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { Button, Hairline } from "@/ui/kit";

/** One thin line per run in flight, from /jobs/active/progress. Nothing renders when no run is live. `only` keeps the line of that one run, so a run page never shows another run's progress. */
export function JobHairline({ only }: { only?: string } = {}) {
  const fx = useFixture();
  const { runs } = useLiveRuns();
  const rowsPct = (r: (typeof runs)[number]) => (r.step?.unit === "rows" && r.step.total ? Math.min(100, (r.step.done / r.step.total) * 100) : (r.pct ?? null));
  const live = runs.filter((r) => (r.status === "queued" || r.status === "running") && (only === undefined || r.version_id === only)).slice(0, 3);
  return (
    <Hairline
      label={t("Runs in progress")}
      items={live.map((r) => ({
        id: r.id,
        label: r.label,
        pct: rowsPct(r),
        meta: `${r.status === "queued" ? t("Queued, place {n}", { n: r.queue_position ?? 1 }) : rowsPct(r) != null ? `${Math.round(rowsPct(r) as number)}%` : t("Working")}${r.eta_s != null ? `, ${t("{time} left", { time: formatDuration(r.eta_s * 1000) })}` : ""}`,
        action: r.version_id ? <Button variant="ghost" href={withFixture(`/run/${r.version_id}`, fx)}>{t("Open")}</Button> : undefined,
      }))}
    />
  );
}
