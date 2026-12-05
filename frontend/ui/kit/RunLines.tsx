"use client";

import { t } from "@/lib/v2/i18n";
import { score as fmt } from "../screens/object/format";
import { PlotLayer } from "./PlotLayer";

export interface RunPoint { n: number | string; axis: string; shown: number | null; measured: number | null }

/** Plot margins in CSS pixels: room for the y labels at the start and the gate labels at the end. */
const L = 30, R = 56, T = 10, B = 20;

/**
 * Shown and measured score per run, gate lines at 70 and 85 labelled at the right end. Measured is drawn only when some
 * run stored it. Draws at the measured size in CSS pixels, so text stays 11 px and lines 1.5 px at every width.
 * Hover shows a crosshair and the run's figures; the points are one keyboard stop (arrow keys), and `onSelect`
 * fires with the run from a click or Enter.
 */
export function RunLines({ points, labels, ariaLabel, onSelect }: { points: RunPoint[]; labels: { shown: string; measured: string; go: string; gate: string }; ariaLabel: string; onSelect?: (point: RunPoint) => void }) {
  const vals = points.flatMap((p) => [p.shown, p.measured]).filter((v): v is number => v !== null);
  if (points.length < 2 || vals.length === 0) return null;
  const lo = Math.max(0, Math.floor(Math.min(...vals, 70) / 10) * 10 - 10);
  const hasMeasured = points.some((p) => p.measured !== null && p.shown !== null && p.measured !== p.shown);
  const describe = (i: number) => {
    const p = points[i];
    const parts = [p.shown !== null ? `${labels.shown} ${fmt(p.shown)}` : null, hasMeasured && p.measured !== null ? `${labels.measured} ${fmt(p.measured)}` : null].filter(Boolean);
    return `${t("Run {n}", { n: p.n })}, ${p.axis}: ${parts.join(", ")}`;
  };
  const grid = [lo, Math.round((lo + 100) / 20) * 10, 100].filter((v, i, a) => a.indexOf(v) === i && v !== 70 && v !== 85);
  return (
    <PlotLayer n={points.length} label={ariaLabel} describe={describe} onSelect={onSelect ? (i) => onSelect(points[i]) : undefined} inset={(s) => ({ start: L / s.w, end: R / s.w })}>
      {({ w: W, h: H }) => {
        const x = (i: number) => L + (i * (W - L - R)) / (points.length - 1);
        const y = (v: number) => T + ((100 - Math.min(100, Math.max(lo, v))) * (H - T - B)) / (100 - lo);
        const line = (k: "shown" | "measured") => points.map((p, i) => (p[k] === null ? null : `${x(i)},${y(p[k] as number)}`)).filter(Boolean).join(" ");
        const every = Math.max(1, Math.ceil(points.length / Math.max(2, Math.floor((W - L - R) / 120))));
        return (
          <svg className="mx-runlines" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={ariaLabel}>
            <rect className="mx-rl-zone" data-zone="stop" x={L} y={y(70)} width={W - L - R} height={y(lo) - y(70)} />
            <rect className="mx-rl-zone" data-zone="go" x={L} y={y(100)} width={W - L - R} height={y(85) - y(100)} />
            {grid.map((g) => (
              <g key={`y${g}`}>
                <line className="mx-rl-grid" x1={L} x2={W - R} y1={y(g)} y2={y(g)} />
                <text className="mx-ruler-ax" x={L - 4} y={y(g) + 4} textAnchor="end">{g}</text>
              </g>
            ))}
            {([[85, "go", labels.go], [70, "gate", labels.gate]] as const).map(([g, k, name]) => (
              <g key={g}>
                <line className="mx-rl-gate" data-gate={k} x1={L} x2={W - R} y1={y(g)} y2={y(g)} />
                <text className="mx-rl-gate-l" data-gate={k} x={W - R + 6} y={y(g) + 4}>{name}</text>
              </g>
            ))}
            {hasMeasured ? <polyline className="mx-rl-measured" points={line("measured")} fill="none" /> : null}
            <polyline className="mx-rl-shown" points={line("shown")} fill="none" />
            {points.map((p, i) => (p.shown === null || i !== points.length - 1 ? null : <circle key={i} className="mx-rl-dot" cx={x(i)} cy={y(p.shown)} r={3} />))}
            {points.map((p, i) => ((points.length - 1 - i) % every === 0 ? <text key={`a${i}`} className="mx-ruler-ax" x={x(i)} y={H - 4} textAnchor={i === 0 ? "start" : i === points.length - 1 ? "end" : "middle"}>{p.axis}</text> : null))}
            <title>{hasMeasured ? `${labels.shown}, ${labels.measured}` : labels.shown}</title>
          </svg>
        );
      }}
    </PlotLayer>
  );
}
