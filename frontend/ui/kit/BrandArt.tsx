import { t } from "@/lib/v2/i18n";

/**
 * Sign-in illustration: six recessed cycle columns, three raised cards, and under them a score ruler with the 70 and 85 gates.
 * One card crosses 85. Pure SVG, token colours, static (no motion to reduce), no data.
 */
export function BrandArt({ label }: { label?: string }) {
  const col = (i: number) => 8 + i * 76;
  const cards = [[1, 118, 62], [3, 72, 78], [4, 38, 91]] as const;
  const x = (s: number) => 20 + s * 4.4;
  return (
    <svg className="mx-art" viewBox="0 0 480 290" role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
      {[0, 1, 2, 3, 4, 5].map((i) => <rect key={i} x={col(i)} y="8" width="68" height="178" rx="8" fill="var(--mx-panel-rule)" fillOpacity="0.55" />)}
      {cards.map(([c, y, s]) => (
        <g key={c}>
          <rect x={col(c) + 6} y={y} width="56" height="44" rx="6" fill="var(--mx-on-panel)" fillOpacity="0.12" stroke="var(--mx-panel-blue)" strokeOpacity={s >= 85 ? 1 : 0.35} strokeWidth="1.5" />
          <text x={col(c) + 12} y={y + 28} fontSize="11" fill="var(--mx-on-panel)">{s}</text>
        </g>
      ))}
      <g transform="translate(0 226)">
        <line x1="20" x2="460" y1="20" y2="20" stroke="var(--mx-panel-rule)" strokeWidth="8" strokeLinecap="round" />
        {[70, 85].map((g) => (
          <g key={g}>
            <line x1={x(g)} x2={x(g)} y1="0" y2="40" stroke="var(--mx-panel-blue)" strokeWidth="1.5" strokeDasharray="3 3" />
            <text x={x(g)} y="56" fontSize="11" textAnchor="middle" fill="var(--mx-on-panel)">{g}</text>
          </g>
        ))}
        {[62, 78, 91].map((s) => <circle key={s} cx={x(s)} cy="20" r="3" fill="var(--mx-on-panel)" />)}
        <text x="20" y="56" fontSize="11" fill="var(--mx-on-panel)">{t("Held")}</text>
        <text x="460" y="56" fontSize="11" textAnchor="end" fill="var(--mx-on-panel)">{t("Ready")}</text>
      </g>
    </svg>
  );
}
