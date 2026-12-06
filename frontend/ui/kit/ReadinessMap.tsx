"use client";

import { useRef } from "react";
import { useBoxSize } from "./PlotLayer";

export interface ReadinessItem { module: string; label: string; composite_score: number }
const tone = (s: number) => (s >= 85 ? "go" : s >= 70 ? "watch" : "stop");
// ponytail: average 11px sans glyph width, not measured; switch to getComputedTextLength if a font runs wider.
const CH = 6.5;
/** Cut text to fit `px` pixels with an ellipsis; the full text goes in a <title> tooltip. */
export const fit = (s: string, px: number) => {
  const n = Math.floor(px / CH);
  return s.length <= n ? s : n < 2 ? "" : `${s.slice(0, n - 1).trimEnd()}\u2026`;
};

/** Objects as markers on one 0 to 100 ruler with zones at 70 and 85. The ruler starts at the lowest tenth below the lowest score (never above 60) so clustered scores spread out. Markers whose labels would collide stack into separate rows. */
export function ReadinessMap({ items, ariaLabel, zoneLabels }: { items: ReadinessItem[]; ariaLabel: string; zoneLabels: { stop: string; watch: string; go: string } }) {
  const sorted = [...items].sort((a, b) => a.composite_score - b.composite_score);
  const lo = Math.min(60, Math.max(0, Math.floor((sorted[0]?.composite_score ?? 0) / 10) * 10 - 10));
  // 1:1 CSS pixels: the viewBox is the measured width, so labels stay 11px at every width.
  const ref = useRef<SVGSVGElement>(null);
  const LABEL = 160;
  const W = Math.max(160, useBoxSize(ref, { w: 760, h: 0 }).w - LABEL);
  const px = (v: number) => (v - lo) * (W / (100 - lo));
  const rows: number[] = [];
  const lastX: number[] = [];
  for (const it of sorted) {
    let r = 0;
    while (lastX[r] !== undefined && px(it.composite_score) - lastX[r] < LABEL) r++;
    lastX[r] = px(it.composite_score); rows.push(r);
  }
  const depth = Math.max(1, ...rows.map((r) => r + 1));
  const H = 40 + depth * 22;
  return (
    <svg ref={ref} className="mx-rmap" viewBox={`0 0 ${W + LABEL} ${H}`} role="img" aria-label={ariaLabel}>
      {([[lo, 70, "stop", zoneLabels.stop], [70, 85, "watch", zoneLabels.watch], [85, 100, "go", zoneLabels.go]] as const).map(([a, b, k, name]) => (
        <g key={k}>
          <title>{name}</title>
          <rect className="mx-ruler-z" data-tone={k} x={px(a)} y={0} width={px(b) - px(a)} height={20} />
          <text className="mx-ruler-t" x={px(a) + 4} y={14} fontSize={11}>{fit(name, px(b) - px(a) - 8)}</text>
        </g>
      ))}
      {[70, 85].map((g) => <line key={g} className="mx-ruler-gate" x1={px(g)} x2={px(g)} y1={0} y2={H} />)}
      {sorted.map((it, i) => (
        <g key={it.module} data-testid="rmap-mark" data-module={it.module} data-row={rows[i]} className="mx-ruler-mk" transform={`translate(${px(it.composite_score)} ${34 + rows[i] * 22})`}>
          <title>{`${it.label} ${Math.round(it.composite_score)}`}</title>
          <circle className="mx-ruler-dot" data-tone={tone(it.composite_score)} r={5} />
          {/* The score always shows; the label is cut so it ends before the next marker in its row (LABEL apart). */}
          <text className="mx-ruler-t" x={9} y={4} fontSize={11}>{fit(it.label, LABEL - 9 - 8 - (String(Math.round(it.composite_score)).length + 1) * CH)} {Math.round(it.composite_score)}</text>
        </g>
      ))}
    </svg>
  );
}
