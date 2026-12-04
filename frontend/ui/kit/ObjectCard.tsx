export type CycleStep = 1 | 2 | 3 | 4 | 5 | 6;
export interface ObjectCardData { module: string; label: string; composite_score: number | null; previous_score: number | null; step: CycleStep; run_number: number; trend: number[] }
export interface ObjectCardLabels { run: string; action: string; notScored: string; delta?: string; ruler: string }

const tone = (s: number) => (s >= 85 ? "go" : s >= 70 ? "watch" : "stop");

/** Object name, score, a small gate ruler, the run, and the one action for the current step. */
export function ObjectCard({ data, labels, onAction, moved }: { data: ObjectCardData; labels: ObjectCardLabels; onAction?: (d: ObjectCardData) => void; moved?: boolean }) {
  const s = data.composite_score;
  const tr = data.trend.filter((v) => Number.isFinite(v));
  const pts = tr.map((v, i) => `${tr.length > 1 ? (i / (tr.length - 1)) * 48 : 24},${16 - (Math.max(0, Math.min(100, v)) / 100) * 16}`).join(" ");
  return (
    <article className="mx-ocard" data-module={data.module} data-moved={moved ? "true" : undefined} data-tone={s === null ? "none" : tone(s)}>
      <header className="mx-ocard-h">
        <h3 className="mx-ocard-n">{data.label}</h3>
        <span className="mx-ocard-s mx-num">{s === null ? labels.notScored : Math.round(s * 10) / 10}</span>
      </header>
      <svg className="mx-ocard-ruler" viewBox="0 0 100 10" role="img" aria-label={labels.ruler}>
        <rect className="mx-ruler-z" data-tone="stop" x="0" y="3" width="70" height="4" />
        <rect className="mx-ruler-z" data-tone="watch" x="70" y="3" width="15" height="4" />
        <rect className="mx-ruler-z" data-tone="go" x="85" y="3" width="15" height="4" />
        {s === null ? null : <circle className="mx-ruler-dot" data-tone={tone(s)} cx={Math.max(0, Math.min(100, s))} cy="5" r="3" />}
      </svg>
      <div className="mx-ocard-m">
        <span className="mx-muted">{labels.run}</span>
        {labels.delta ? <span className="mx-muted mx-num">{labels.delta}</span> : null}
        {pts ? <svg className="mx-ocard-spark" viewBox="0 0 48 16" aria-hidden="true"><polyline points={pts} fill="none" stroke="currentColor" strokeWidth="1.5" vectorEffect="non-scaling-stroke" /></svg> : null}
      </div>
      <button type="button" className="mx-btn" data-variant="secondary" onClick={() => onAction?.(data)}>{labels.action}</button>
    </article>
  );
}
