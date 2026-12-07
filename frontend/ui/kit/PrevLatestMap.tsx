import Link from "next/link";
import "./prevlatest.css";

export interface PrevLatestItem { id: string; label: string; previous: number | null; latest: number; href?: string }
const pct = (v: number, lo: number) => `${Math.max(0, Math.min(100, ((v - lo) / (100 - lo)) * 100))}%`;

/** One row per object on a shared axis: hollow dot at the previous run, solid dot at the latest run, the score at the end, zone bands and the 70 and 85 gates behind. The axis starts at 40 or the lowest tenth below the lowest score. */
export function PrevLatestMap({ items, ariaLabel, axis }: { items: PrevLatestItem[]; ariaLabel: string; axis: { held: string; ready: string } }) {
  const all = items.flatMap((i) => (i.previous === null ? [i.latest] : [i.latest, i.previous]));
  const lo = Math.min(40, Math.floor(Math.min(...all, 100) / 10) * 10);
  const sorted = [...items].sort((a, b) => b.latest - a.latest);
  const zones = { "--mx-pl-70": pct(70, lo), "--mx-pl-85": pct(85, lo) } as React.CSSProperties;
  return (
    <div className="mx-pl" role="img" aria-label={ariaLabel} style={zones}>
      {sorted.map((i) => {
        const tone = i.latest >= 85 ? "go" : i.latest >= 70 ? "watch" : "stop";
        const from = i.previous === null ? i.latest : Math.min(i.previous, i.latest);
        const to = i.previous === null ? i.latest : Math.max(i.previous, i.latest);
        return (
          <div key={i.id} className="mx-pl-row" title={`${i.label}: ${i.previous === null ? "" : `${Math.round(i.previous)} → `}${Math.round(i.latest)}`}>
            <span className="mx-pl-l">{i.href ? <Link href={i.href}>{i.label}</Link> : i.label}</span>
            <span className="mx-pl-track">
              <span className="mx-pl-line" style={{ insetInlineStart: pct(from, lo), inlineSize: `calc(${pct(to, lo)} - ${pct(from, lo)})` }} />
              {i.previous === null ? null : <span className="mx-pl-dot" data-hollow="" style={{ insetInlineStart: pct(i.previous, lo) }} />}
              <span className="mx-pl-dot" data-tone={tone} style={{ insetInlineStart: pct(i.latest, lo) }} />
              <b className="mx-pl-n" style={{ insetInlineStart: `calc(${pct(Math.max(i.latest, i.previous ?? 0), lo)} + 0.9rem)` }}>{Math.round(i.latest)}</b>
            </span>
          </div>
        );
      })}
      <div className="mx-pl-row" aria-hidden="true">
        <span className="mx-pl-l" />
        <span className="mx-pl-axis">
          <span style={{ insetInlineStart: 0 }}>{lo}</span>
          <span style={{ insetInlineStart: pct(70, lo) }} data-mid="">{axis.held}</span>
          <span style={{ insetInlineStart: pct(85, lo) }} data-mid="">{axis.ready}</span>
          <span style={{ insetInlineEnd: 0 }}>100</span>
        </span>
      </div>
    </div>
  );
}
