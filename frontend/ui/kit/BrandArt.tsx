/** Sign-in illustration: the mark enlarged beside a gate ruler with markers climbing past 70 and 85. Pure SVG, token colours, no data. */
export function BrandArt({ label }: { label?: string }) {
  const marks = [[34, 0], [58, 1], [76, 2], [91, 3]] as const;
  return (
    <svg className="mx-art" viewBox="0 0 480 360" role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
      <rect x="0" y="0" width="480" height="360" fill="var(--mx-panel)" />
      <g transform="translate(40 40) scale(3.5)">
        <path d="M19 2.325A14 14 0 1 0 19 29.675Z" fill="var(--mx-on-panel)" />
        <path d="M21.5 3.126A14 14 0 0 1 21.5 28.874Z" fill="var(--mx-panel-blue)" />
      </g>
      <g transform="translate(40 250)">
        <line x1="0" x2="400" y1="30" y2="30" stroke="var(--mx-panel-rule)" strokeWidth="2" />
        {[70, 85].map((g) => <line key={g} x1={g * 4} x2={g * 4} y1="0" y2="60" stroke="var(--mx-panel-blue)" strokeWidth="1.5" />)}
        {marks.map(([s, i]) => <circle key={s} cx={s * 4} cy={30 - i * 6} r="6" fill="var(--mx-on-panel)" />)}
      </g>
    </svg>
  );
}
