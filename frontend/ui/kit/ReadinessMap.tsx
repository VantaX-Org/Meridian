export interface ReadinessItem { module: string; label: string; composite_score: number }
const tone = (s: number) => (s >= 85 ? "go" : s >= 70 ? "watch" : "stop");

/** Objects as markers on one 0 to 100 ruler with zones at 70 and 85. Markers within 6 points stack into separate rows. */
export function ReadinessMap({ items, ariaLabel, zoneLabels }: { items: ReadinessItem[]; ariaLabel: string; zoneLabels: { stop: string; watch: string; go: string } }) {
  const sorted = [...items].sort((a, b) => a.composite_score - b.composite_score);
  const rows: number[] = [];
  const lastX: number[] = [];
  for (const it of sorted) {
    let r = 0;
    while (lastX[r] !== undefined && it.composite_score - lastX[r] < 6) r++;
    lastX[r] = it.composite_score; rows.push(r);
  }
  const depth = Math.max(1, ...rows.map((r) => r + 1));
  const H = 40 + depth * 22;
  return (
    <svg className="mx-rmap" viewBox={`0 0 600 ${H}`} role="img" aria-label={ariaLabel}>
      {([[0, 70, "stop", zoneLabels.stop], [70, 85, "watch", zoneLabels.watch], [85, 100, "go", zoneLabels.go]] as const).map(([a, b, k, name]) => (
        <g key={k}>
          <rect className="mx-ruler-z" data-tone={k} x={a * 6} y={0} width={(b - a) * 6} height={20} />
          <text className="mx-ruler-t" x={a * 6 + 4} y={14} fontSize={11}>{name}</text>
        </g>
      ))}
      {[70, 85].map((g) => <line key={g} className="mx-ruler-gate" x1={g * 6} x2={g * 6} y1={0} y2={H} />)}
      {sorted.map((it, i) => (
        <g key={it.module} data-testid="rmap-mark" data-module={it.module} data-row={rows[i]} className="mx-ruler-mk" transform={`translate(${it.composite_score * 6} ${34 + rows[i] * 22})`}>
          <circle className="mx-ruler-dot" data-tone={tone(it.composite_score)} r={5} />
          <text className="mx-ruler-t" x={9} y={4} fontSize={11}>{it.label} {Math.round(it.composite_score)}</text>
        </g>
      ))}
    </svg>
  );
}
