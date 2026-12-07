import "./gatecells.css";

const tone = (s: number) => (s >= 85 ? "go" : s >= 70 ? "watch" : "stop");

/** A score as a number and a bar with ticks at the 70 and 85 gates. */
export function ScoreGateBar({ score, empty, label }: { score: number | null; empty: string; label: string }) {
  if (score === null) return <span className="mx-muted">{empty}</span>;
  return (
    <span className="mx-gb" role="img" aria-label={label}>
      <b className="mx-num">{Math.round(score)}</b>
      <span className="mx-gb-track"><span className="mx-gb-fill" data-tone={tone(score)} style={{ inlineSize: `${Math.max(0, Math.min(100, score))}%` }} /><i style={{ insetInlineStart: "70%" }} /><i style={{ insetInlineStart: "85%" }} /></span>
    </span>
  );
}

/** A small line of the last scores, oldest to newest, drawn in the tone of the newest. */
export function TableSpark({ values, label }: { values: number[]; label: string }) {
  if (values.length < 2) return <span className="mx-muted">·</span>;
  const lo = Math.min(...values), hi = Math.max(...values), span = hi - lo || 1;
  const pts = values.map((v, i) => `${(i / (values.length - 1)) * 60},${18 - ((v - lo) / span) * 16 - 1}`).join(" ");
  return <svg className="mx-gs" viewBox="0 0 60 18" width="60" height="18" role="img" aria-label={label} data-tone={tone(values[values.length - 1])}><polyline points={pts} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" /></svg>;
}

/** A per-country score, tinted by the gate it falls in. */
export function CountryCell({ score, empty, title }: { score: number | null | undefined; empty: string; title: string }) {
  if (score === null || score === undefined) return <span className="mx-muted" title={title}>{empty}</span>;
  return <span className="mx-cc" data-tone={tone(score)} title={title}>{Math.round(score)}</span>;
}
