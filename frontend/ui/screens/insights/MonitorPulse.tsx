"use client";

/** The Monitor stage visual: the composite score of every run in the last 30 days, from GET /scores/history. */
import { useState } from "react";
import { getScoreHistory } from "@/lib/api/v2/score";
import { t } from "@/lib/v2/i18n";
import { TrendArea } from "@/ui/kit";
import { day, useQ } from "./shared";

const WINDOW_MS = 30 * 24 * 3600 * 1000;

export function MonitorPulse() {
  const [now] = useState(() => Date.now());
  const q = useQ("monitor-pulse", getScoreHistory);
  if (q.isError) return <p className="mx-muted" role="status">{t("The score history could not be loaded")}</p>;
  if (q.isLoading) return <p className="mx-muted" role="status">{t("Loading")}</p>;
  const cutoff = now - WINDOW_MS;
  const runs = [...(q.data?.history ?? [])].reverse().filter((r) => Date.parse(r.run_at) >= cutoff);
  return (
    <TrendArea height={96} gates label={t("Composite score of each run in the last 30 days")} emptyLabel={t("No scored run in the last 30 days")}
      points={runs.map((r) => ({ axis: r.run_at, title: day(r.run_at), value: r.under_current.composite }))} />
  );
}
