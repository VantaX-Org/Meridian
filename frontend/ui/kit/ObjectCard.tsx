import Link from "next/link";

export type CycleStep = 1 | 2 | 3 | 4 | 5 | 6;
export interface ObjectCardData { module: string; label: string; composite_score: number | null; previous_score: number | null; step: CycleStep; run_number: number; trend: number[] }
export interface ObjectCardLabels { run: string; action: string; notScored: string; delta?: string; ruler: string }

const tone = (s: number) => (s >= 85 ? "go" : s >= 70 ? "watch" : "stop");
const clamp = (v: number) => Math.max(0, Math.min(100, v));
/** Spark box in CSS pixels (64 by 20), padded so the end dot is never clipped. */
const SW = 64, SH = 20, SP = 3;

/**
 * Tier 2 object card: name, score in its tone, a 6 px gate ruler with ticks at 70 and 85, the run line with the change
 * since the last run, a 64 by 20 sparkline with an end dot, and the one action for the current step. With `href` the whole
 * card is a stretched link to the object; the action button stays its own target.
 */
export function ObjectCard({ data, labels, onAction, moved, href }: { data: ObjectCardData; labels: ObjectCardLabels; onAction?: (d: ObjectCardData) => void; moved?: boolean; href?: string }) {
  const s = data.composite_score;
  const tr = data.trend.filter((v) => Number.isFinite(v));
  const xy = tr.map((v, i) => [SP + (tr.length > 1 ? (i / (tr.length - 1)) * (SW - 2 * SP) : (SW - 2 * SP) / 2), SP + (1 - clamp(v) / 100) * (SH - 2 * SP)] as const);
  const end = xy[xy.length - 1];
  const delta = s !== null && data.previous_score !== null ? s - data.previous_score : null;
  return (
    <article className="mx-ocard" data-module={data.module} data-moved={moved ? "true" : undefined} data-tone={s === null ? "none" : tone(s)}>
      <header className="mx-ocard-h">
        <h3 className="mx-ocard-n">{href ? <Link className="mx-ocard-link" href={href}>{data.label}</Link> : data.label}</h3>
        <span className="mx-ocard-score mx-num" data-tone={s === null ? undefined : tone(s)}>{s === null ? labels.notScored : Math.round(s * 10) / 10}</span>
      </header>
      <svg className="mx-ocard-ruler" viewBox="0 0 100 12" preserveAspectRatio="none" role="img" aria-label={labels.ruler}>
        <rect className="mx-ruler-z" data-tone="stop" x="0" y="3" width="70" height="6" />
        <rect className="mx-ruler-z" data-tone="watch" x="70" y="3" width="15" height="6" />
        <rect className="mx-ruler-z" data-tone="go" x="85" y="3" width="15" height="6" />
        {[70, 85].map((g) => <line key={g} className="mx-ocard-tick" x1={g} x2={g} y1="0" y2="12" vectorEffect="non-scaling-stroke" />)}
        {s === null ? null : <rect className="mx-ruler-dot" data-tone={tone(s)} x={clamp(s) - 0.75} y="0" width="1.5" height="12" />}
      </svg>
      <div className="mx-ocard-ticks" aria-hidden="true"><span style={{ insetInlineStart: "70%" }}>70</span><span style={{ insetInlineStart: "85%" }}>85</span></div>
      <div className="mx-ocard-m">
        <p className="mx-ocard-sub">
          <span>{labels.run}</span>
          {labels.delta ? <>{", "}<span className="mx-num" data-tone={delta === null || delta === 0 ? undefined : delta > 0 ? "up" : "down"}>{labels.delta}</span></> : null}
        </p>
        {end ? (
          <svg className="mx-ocard-spark" viewBox={`0 0 ${SW} ${SH}`} aria-hidden="true">
            <polyline points={xy.map(([x, y]) => `${x},${y}`).join(" ")} fill="none" stroke="currentColor" strokeWidth="1.5" />
            <circle cx={end[0]} cy={end[1]} r="2.5" fill="currentColor" />
          </svg>
        ) : null}
      </div>
      <button type="button" className="mx-btn" data-variant="secondary" onClick={() => onAction?.(data)}>{labels.action}</button>
    </article>
  );
}
