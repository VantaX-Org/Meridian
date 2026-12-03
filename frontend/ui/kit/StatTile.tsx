import type { ReactNode } from "react";
import { formatCompact } from "@/lib/format";

/** Signed change against the previous run, the same shape KpiStrip draws. `tone` colours it only when the direction means something. */
export interface StatDelta { text: string; dir?: "up" | "down"; tone?: "good" | "bad" }

/** Builds a StatDelta from a signed change. Zero keeps the words and drops the arrow; `higherIsBetter` picks the tone. */
export function deltaOf(change: number | null | undefined, text: string, higherIsBetter = true): StatDelta | null {
  if (change === null || change === undefined || Number.isNaN(change)) return null;
  if (change === 0) return { text };
  const up = change > 0;
  return { text, dir: up ? "up" : "down", tone: up === higherIsBetter ? "good" : "bad" };
}

/** A big number with a label, an optional delta against the previous run, an optional note and an optional
 * proportional bar (0 to 100). A plain number is formatted here, grouped below 100,000 and compact above, so every
 * tile reads the same way. */
export function StatTile({ label, value, delta, note, bar, barTone, onSelect, title, selected }: { label: string; value: ReactNode; delta?: StatDelta | null; note?: string; bar?: number; barTone?: "pass" | "data"; onSelect?: () => void; title?: string; selected?: boolean }) {
  return (
    <div className="mx-stat" data-link={onSelect ? "" : undefined} data-selected={selected ? "true" : undefined} title={title}>
      <dt>{onSelect ? <button type="button" className="mx-hit" aria-pressed={selected} onClick={onSelect}>{label}</button> : label}</dt>
      <dd className="mx-big mx-num">{typeof value === "number" ? formatCompact(value) : value}</dd>
      {delta ? <dd className="mx-kpi-d" data-tone={delta.tone}>{delta.dir ? <span aria-hidden="true">{delta.dir === "up" ? "\u2191" : "\u2193"} </span> : null}{delta.text}</dd> : null}
      {note ? <dd className="mx-muted">{note}</dd> : null}
      {bar === undefined ? null : <dd><span className="mx-bar" aria-hidden="true"><span data-k={barTone ?? "data"} style={{ inlineSize: `${Math.max(0, Math.min(100, bar))}%` }} /></span></dd>}
    </div>
  );
}
