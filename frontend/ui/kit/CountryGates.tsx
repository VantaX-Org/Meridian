import type { RulerTone } from "./ScoreRuler";

export interface CountryRow {
  code: string;
  /** Translated name; equal to code when there is none. */
  name: string;
  score: number | null;
  records?: number | null;
  failing?: number | null;
}

const tone = (s: number): RulerTone => (s >= 85 ? "go" : s >= 70 ? "watch" : "stop");
const one = (n: number) => Math.round(n * 10) / 10;

/**
 * One bar per country on a 0 to 100 track with ticks at the 70 and 85 gates. The fill takes the gate tone, the number
 * sits at the end. Takes translated strings, no i18n inside.
 */
export function CountryGates({ rows, label, note, noScore }: {
  rows: CountryRow[]; label: string;
  /** "4,200 records, 310 failing" style text under a row. */
  note?: (r: CountryRow) => string | null;
  noScore: string;
}) {
  return (
    <ul className="mx-cg" aria-label={label}>
      {rows.map((r) => {
        const sub = note?.(r) ?? null;
        const v = r.score === null ? noScore : String(one(r.score));
        return (
          <li key={r.code} data-testid="country-gate" data-tone={r.score === null ? "none" : tone(r.score)}>
            <span className="mx-cg-l">
              <span className="mx-cg-code">{r.code}</span>
              {r.name !== r.code && <span className="mx-cg-name">{r.name}</span>}
            </span>
            <span className="mx-cg-track" role="img" aria-label={`${r.name}: ${v}`}>
              <span className="mx-cg-fill" style={{ inlineSize: `${Math.max(0, Math.min(100, r.score ?? 0))}%` }} />
              <i className="mx-cg-gate" style={{ insetInlineStart: "70%" }} />
              <i className="mx-cg-gate" style={{ insetInlineStart: "85%" }} />
            </span>
            <span className="mx-cg-v mx-num">{v}</span>
            {sub && <span className="mx-cg-note">{sub}</span>}
          </li>
        );
      })}
    </ul>
  );
}
