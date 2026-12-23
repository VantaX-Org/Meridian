"use client";

/** Why an object has the exit date it has: per class what remains, the weekly rates, the rate needed, and the reasons in words. Rates are records a week, never per person. */
import { formatInt } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import type { Forecast, OpenClass, ReadinessItem } from "@/lib/api/v2/readiness-forecast";
import { Badge, DataTable, Sheet, StatTile } from "@/ui/kit";
import { when } from "./common";
import { className, stageName, statusText, statusTone } from "./forecastText";

const num = (n: number | null | undefined): string => (n === null || n === undefined ? t("n/a") : formatInt(Math.round(n * 10) / 10));
const CLASSES: OpenClass[] = ["rule", "decision", "load"];

/** The date cell of a forecast: the P50 date, or the reason there is none. */
export const exitText = (f: Forecast | null): string =>
  !f ? t("n/a") : f.status === "no_history" ? t("No throughput measured yet") : f.status === "not_converging" || !f.exit_p50 ? t("No date") : when(f.exit_p50);

export function ForecastSheet({ item, onClose, planHref }: { item: ReadinessItem | null; onClose: () => void; planHref?: string }) {
  const f = item?.forecast ?? null;
  return (
    <Sheet open={!!item} onClose={onClose} label={t("Forecast")} closeLabel={t("Close")}>
      {item && f ? (
        <div className="mx-col">
          <h2 className="mx-card-t">{item.label}</h2>
          <p><Badge tone={statusTone(f.status)}>{statusText(f.status, f.deadline_stage)}</Badge></p>
          {f.status === "no_history" ? <p className="mx-muted">{t("Appears after the first week of decisions")}</p> : null}
          {f.status === "no_deadline" ? <p className="mx-muted">{planHref ? <a href={planHref}>{t("Plan the next mock to see who will miss it")}</a> : t("Plan the next mock to see who will miss it")}</p> : null}
          <dl className="mx-tiles">
            <StatTile label={t("Exit date")} value={exitText(f)} note={f.exit_early && f.exit_late ? t("{a} to {b}", { a: when(f.exit_early), b: when(f.exit_late) }) : undefined} />
            <StatTile label={t("Deadline")} value={f.deadline ? when(f.deadline) : t("n/a")} note={f.deadline_stage ? stageName(f.deadline_stage) : undefined} />
            <StatTile label={t("Needed per week")} value={num(f.required_per_week)} note={t("Records closed per week to make the deadline")} />
            <StatTile label={t("Confidence")} value={f.confidence ?? t("n/a")} note={t("From the weeks that had any closure")} />
          </dl>
          <DataTable label={t("Work by kind")} height={180} rows={CLASSES} rowKey={(c) => c} columns={[
            { key: "c", label: t("Kind"), render: (c) => className(c) },
            { key: "r", label: t("Remaining"), align: "end", render: (c) => num(f.by_class[c].remaining) },
            { key: "cl", label: t("Closed per week"), align: "end", render: (c) => num(f.by_class[c].closed_per_week) },
            { key: "ar", label: t("Arrived per week"), align: "end", render: (c) => num(f.by_class[c].arrived_per_week) },
            { key: "n", label: t("Net per week"), align: "end", render: (c) => num(f.by_class[c].net_per_week) },
          ]} />
          <ul className="lb-list">{f.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
          <p className="mx-muted">{t("Rates are records closed per calendar week, net of what arrived. They are not measured per person.")}</p>
        </div>
      ) : null}
    </Sheet>
  );
}
