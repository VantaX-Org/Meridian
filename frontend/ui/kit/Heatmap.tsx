export interface HeatRow { module: string; group?: string; scores: Record<string, number | null>; tier?: Record<string, string>; coverage?: number; critical?: number; cap_reason?: string }
/** Five blue steps: value 0 to 100 maps to band 1 to 5. Printed values keep colour from carrying the meaning alone. */
export const heatBand = (n: number): 1 | 2 | 3 | 4 | 5 => (n >= 90 ? 5 : n >= 75 ? 4 : n >= 60 ? 3 : n >= 40 ? 2 : 1);

export function Heatmap({ rows, dimensions, nameOf, dimName, naLabel, ariaLabel }: { rows: HeatRow[]; dimensions: string[]; nameOf: (module: string) => string; dimName: (dim: string) => string; naLabel: string; ariaLabel: string }) {
  return (
    <table className="mx-heat" aria-label={ariaLabel}>
      <thead><tr><th scope="col" />{dimensions.map((d) => <th key={d} scope="col">{dimName(d)}</th>)}</tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.module} data-module={r.module} title={r.cap_reason}>
            <th scope="row">{nameOf(r.module)}</th>
            {dimensions.map((d) => {
              const n = r.scores[d];
              return n === null || n === undefined
                ? <td key={d} className="mx-heat-c mx-num" data-band="none">{naLabel}</td>
                : <td key={d} className="mx-heat-c mx-num" data-band={heatBand(n)} data-tier={r.tier?.[d]}>{Math.round(n)}</td>;
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
