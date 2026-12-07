"use client";

import { t } from "@/lib/v2/i18n";
import { PlotLayer } from "./PlotLayer";

export interface ScoreSeries { id: string; label: string; /** One value per axis entry, null where the object has no run. */ values: (number | null)[] }

const TONES = ["var(--mx-cobalt)", "var(--mx-ink)", "var(--mx-primary-light)", "var(--mx-ink-3)", "var(--mx-go)", "var(--mx-watch)", "var(--mx-primary-dark)", "var(--mx-stop)"];
const L = 30, R = 120, T = 10, B = 20;

/** One line per object over the same runs, gates at 85 and 70, each line labelled at its end with its latest score. */
export function ScoreLines({ axis, series, ariaLabel, label }: { axis: string[]; series: ScoreSeries[]; ariaLabel: string; label: { go: string; gate: string } }) {
  const vals = series.flatMap((s) => s.values).filter((v): v is number => v !== null);
  if (axis.length < 2 || vals.length === 0) return null;
  const lo = Math.max(0, Math.floor(Math.min(...vals, 70) / 10) * 10 - 10);
  const hi = Math.min(100, Math.max(90, Math.ceil(Math.max(...vals) / 5) * 5));
  const describe = (i: number) => `${axis[i]}: ${series.filter((s) => s.values[i] != null).map((s) => `${s.label} ${Math.round(s.values[i] as number)}`).join(", ")}`;
  return (
    <PlotLayer n={axis.length} label={ariaLabel} describe={describe} inset={(s) => ({ start: L / s.w, end: R / s.w })}>
      {({ w: W, h: H }) => {
        const x = (i: number) => L + (i * (W - L - R)) / (axis.length - 1);
        const y = (v: number) => T + ((hi - Math.min(hi, Math.max(lo, v))) * (H - T - B)) / (hi - lo);
        const grid = [lo, Math.round((lo + hi) / 20) * 10, hi].filter((v, i, a) => a.indexOf(v) === i && v !== 70 && v !== 85);
        const ends = series.map((s, k) => {
          const i = s.values.reduce<number>((a, v, j) => (v != null ? j : a), -1);
          return { s, k, i, v: i >= 0 ? (s.values[i] as number) : null };
        }).filter((e) => e.v !== null).sort((a, b) => (b.v as number) - (a.v as number));
        // Keep end labels one text line apart.
        let prev = -Infinity;
        const ly = ends.map((e) => { const yy = Math.max(y(e.v as number), prev + 12); prev = yy; return yy; });
        return (
          <svg className="mx-runlines" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={ariaLabel}>
            <rect className="mx-rl-zone" data-zone="stop" x={L} y={y(70)} width={W - L - R} height={Math.max(0, y(lo) - y(70))} />
            <rect className="mx-rl-zone" data-zone="go" x={L} y={y(hi)} width={W - L - R} height={Math.max(0, y(85) - y(hi))} />
            {grid.map((g) => (
              <g key={`y${g}`}><line className="mx-rl-grid" x1={L} x2={W - R} y1={y(g)} y2={y(g)} /><text className="mx-ruler-ax" x={L - 4} y={y(g) + 4} textAnchor="end">{g}</text></g>
            ))}
            {([[85, "go", label.go], [70, "gate", label.gate]] as const).map(([g, k, name]) => (
              <g key={g}><line className="mx-rl-gate" data-gate={k} x1={L} x2={W - R} y1={y(g)} y2={y(g)} /><text className="mx-rl-gate-l" data-gate={k} x={L + 4} y={y(g) - 4}>{`${name} ${g}`}</text></g>
            ))}
            {series.map((s, k) => (
              <polyline key={s.id} points={s.values.map((v, i) => (v === null ? null : `${x(i)},${y(v)}`)).filter(Boolean).join(" ")} fill="none" stroke={TONES[k % TONES.length]} strokeWidth={1.5} />
            ))}
            {ends.map((e, j) => (
              <g key={e.s.id}>
                <circle cx={x(e.i)} cy={y(e.v as number)} r={3} fill={TONES[e.k % TONES.length]} />
                <text className="mx-ruler-ax" x={x(e.i) + 8} y={ly[j] + 4}>{`${e.s.label} ${Math.round(e.v as number)}`}</text>
              </g>
            ))}
            {axis.map((a, i) => ((axis.length - 1 - i) % Math.max(1, Math.ceil(axis.length / 8)) === 0 ? <text key={`a${i}`} className="mx-ruler-ax" x={x(i)} y={H - 4} textAnchor={i === 0 ? "start" : "middle"}>{a}</text> : null))}
            <title>{t("Score by run")}</title>
          </svg>
        );
      }}
    </PlotLayer>
  );
}
