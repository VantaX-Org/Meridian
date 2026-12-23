import "./intervalbar.css";

export type IntervalTone = "go" | "watch" | "stop";

/** Where a measured share falls against a floor and a target. Values are 0 to 1. The band is the confidence interval, the tick the point. Words come from the caller, so nothing rests on colour. */
export function IntervalBar({ low, high, point, floor, target, label }: { low: number | null; high: number | null; point?: number | null; floor?: number | null; target?: number | null; label: string }) {
  if (low == null || high == null) return <span className="mx-muted" role="img" aria-label={label}>{"\u2014"}</span>;
  const pc = (v: number) => `${Math.max(0, Math.min(100, v * 100))}%`;
  const tone: IntervalTone = floor == null ? "watch" : low >= floor ? "go" : high < floor ? "stop" : "watch";
  return (
    <span className="mx-ival" role="img" aria-label={label} title={label}>
      <span className="mx-ival-track" />
      <span className="mx-ival-band" data-tone={tone} style={{ insetInlineStart: pc(low), inlineSize: `calc(${pc(high)} - ${pc(low)})` }} />
      {point != null ? <span className="mx-ival-pt" style={{ insetInlineStart: pc(point) }} /> : null}
      {floor != null ? <span className="mx-ival-rule" data-k="floor" style={{ insetInlineStart: pc(floor) }} /> : null}
      {target != null ? <span className="mx-ival-rule" data-k="target" style={{ insetInlineStart: pc(target) }} /> : null}
    </span>
  );
}
