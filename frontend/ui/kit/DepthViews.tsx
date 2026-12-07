import "./depthviews.css";
import type { ReactNode } from "react";

export interface FailHeatRow { id: string; head: ReactNode; cells: Record<string, number> }
export interface FailHeatCol { key: string; label: string }

/** Failing records by rule (rows) and column. Darker means more failing records; every cell prints its count. */
export function FailHeat({ rows, columns, ariaLabel, none }: { rows: FailHeatRow[]; columns: FailHeatCol[]; ariaLabel: string; none: string }) {
  const max = Math.max(1, ...rows.flatMap((r) => Object.values(r.cells)));
  return (
    <div className="mx-fheat-wrap" role="region" aria-label={ariaLabel} tabIndex={0}>
    <table className="mx-fheat" aria-label={ariaLabel}>
      <thead><tr><th scope="col" />{columns.map((c) => <th key={c.key} scope="col">{c.label}</th>)}</tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.id}>
            <th scope="row">{r.head}</th>
            {columns.map((c) => {
              const n = r.cells[c.key] ?? 0;
              return <td key={c.key} className="mx-num" data-l={n === 0 ? 0 : Math.min(4, Math.ceil((n / max) * 4))}>{n === 0 ? none : n.toLocaleString()}</td>;
            })}
          </tr>
        ))}
      </tbody>
    </table>
    </div>
  );
}

export interface StackItem { id: string; label: string; auto: number; manual: number }

/** One bar per group, split into what Meridian fixes by rule and what needs a person. All bars share one scale. */
export function StackBars({ items, label, autoLabel, manualLabel }: { items: StackItem[]; label: string; autoLabel: string; manualLabel: string }) {
  const max = Math.max(1, ...items.map((i) => i.auto + i.manual));
  return (
    <div>
      <p className="mx-stack-key"><span><i data-k="auto" aria-hidden="true" />{autoLabel}</span><span><i data-k="manual" aria-hidden="true" />{manualLabel}</span></p>
      <ul className="mx-stack" aria-label={label}>
        {items.map((i) => (
          <li key={i.id} title={`${i.label}: ${autoLabel} ${i.auto.toLocaleString()}, ${manualLabel} ${i.manual.toLocaleString()}`}>
            <span>{i.label}</span>
            <span className="mx-stack-bar" aria-hidden="true">
              <span data-k="auto" style={{ inlineSize: `${(i.auto / max) * 100}%` }} />
              <span data-k="manual" style={{ inlineSize: `${(i.manual / max) * 100}%` }} />
            </span>
            <span className="mx-num">{(i.auto + i.manual).toLocaleString()}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
