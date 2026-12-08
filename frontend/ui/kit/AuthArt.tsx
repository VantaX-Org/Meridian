import { t } from "@/lib/v2/i18n";

/**
 * Sign-in art: a meridian globe over the readiness ruler with its two gates (70 and 85).
 * Decorative SVG on token colours, static, carries no record data.
 */
export function AuthArt() {
  const x = (s: number) => 20 + s * 4.4;
  return (
    <svg className="mx-art" viewBox="0 0 480 300" aria-hidden="true">
      <g fill="none" stroke="var(--mx-panel-rule)" strokeWidth="1.5">
        <circle cx="240" cy="116" r="100" />
        <ellipse cx="240" cy="116" rx="44" ry="100" />
        <ellipse cx="240" cy="116" rx="82" ry="100" />
        <line x1="140" x2="340" y1="116" y2="116" />
        <path d="M156 66H324M156 166H324" />
      </g>
      <path d="M240 16C196 66 196 166 240 216" fill="none" stroke="var(--mx-panel-blue)" strokeWidth="2.5" />
      {/* The noon line: the sun stands on the meridian, and nothing is in shadow. */}
      <circle cx="240" cy="16" r="7" fill="var(--mx-panel-blue)" />
      {/* i18n-ignore: a clock face, not a sentence */}
      <text x="240" y="126" fontSize="30" fontWeight="900" textAnchor="middle" fill="var(--mx-on-panel)" style={{ fontFamily: "var(--mx-font-display)" }}>12 : 00</text>
      <g transform="translate(0 246)">
        <line x1="20" x2="460" y1="16" y2="16" stroke="var(--mx-panel-rule)" strokeWidth="8" strokeLinecap="round" />
        {[70, 85].map((g) => (
          <g key={g}>
            <line x1={x(g)} x2={x(g)} y1="0" y2="32" stroke="var(--mx-panel-blue)" strokeWidth="1.5" strokeDasharray="3 3" />
            <text x={x(g)} y="48" fontSize="11" textAnchor="middle" fill="var(--mx-on-panel)">{g}</text>
          </g>
        ))}
        <text x="20" y="48" fontSize="11" fill="var(--mx-on-panel)">{t("Held")}</text>
        <text x="460" y="48" fontSize="11" textAnchor="end" fill="var(--mx-on-panel)">{t("Ready")}</text>
      </g>
    </svg>
  );
}
