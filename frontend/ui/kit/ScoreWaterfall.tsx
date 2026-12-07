import { t } from "@/lib/v2/i18n";

export interface ScoreStep { label: string; delta: number }

/**
 * Score waterfall: floating bars from the starting score to the current one, one bar per change.
 * Rises are lime on the ink stage; falls are hold-coloured. Every bar carries its value as text.
 */
export function ScoreWaterfall({ start, steps, startLabel, endLabel, label, height = 260 }: { start: number; steps: ScoreStep[]; startLabel?: string; endLabel?: string; label?: string; height?: number }) {
  const W = 800, L = 36, R = 10, T = 22, B = 44, h = height;
  const n = steps.length + 2;
  const bw = (W - L - R) / n;
  const totals = [start];
  for (const s of steps) totals.push(Math.round((totals[totals.length - 1] + s.delta) * 10) / 10);
  const lo = Math.min(...totals) - 4, hi = Math.max(...totals) + 4, ph = h - T - B;
  const Y = (v: number) => T + ph - ((v - lo) / (hi - lo)) * ph;
  const end = totals[totals.length - 1];
  const bar = (i: number, a: number, b: number, tone: "base" | "up" | "down", text: string, name: string) => {
    const x = L + i * bw + bw * 0.16, w = bw * 0.68, y1 = Y(Math.max(a, b)), y2 = Y(Math.min(a, b));
    return (
      <g key={i} data-tone={tone}>
        <rect className="mx-scorewf-bar" x={x} y={y1} width={w} height={Math.max(3, y2 - y1)} rx="3" />
        <text className="mx-scorewf-v" x={x + w / 2} y={y1 - 6} textAnchor="middle">{text}</text>
        {name.split("|").map((part, k) => <text key={k} className="mx-scorewf-n" x={x + w / 2} y={h - 26 + k * 13} textAnchor="middle">{part}</text>)}
      </g>
    );
  };
  return (
    <svg className="mx-scorewf" viewBox={`0 0 ${W} ${h}`} width="100%" role="img" aria-label={label ?? t("Score waterfall")}>
      <line className="mx-scorewf-axis" x1={L} x2={W - R} y1={T + ph} y2={T + ph} />
      {bar(0, lo, start, "base", String(start), startLabel ?? t("Before"))}
      {steps.map((s, i) => [
        bar(i + 1, totals[i], totals[i + 1], s.delta >= 0 ? "up" : "down", `${s.delta >= 0 ? "+" : ""}${s.delta}`, s.label),
        <line key={`l${i}`} className="mx-scorewf-link" x1={L + (i + 1) * bw + bw * 0.84} x2={L + (i + 2) * bw + bw * 0.16} y1={Y(totals[i + 1])} y2={Y(totals[i + 1])} />,
      ])}
      {bar(n - 1, lo, end, "base", String(end), endLabel ?? t("Now"))}
    </svg>
  );
}
