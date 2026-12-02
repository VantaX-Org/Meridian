import type { Severity } from "./SeverityStrip";

export interface BarItem { id: string; label: string; value: number; display?: string; sev?: Severity; title?: string }

/** Ranked horizontal bars, scaled to the largest value (or `max`). With `onSelect` each row is a button that drills in. */
export function BarList({ items, label, max, onSelect, selected }: { items: BarItem[]; label: string; max?: number; onSelect?: (id: string) => void; selected?: string | null }) {
  const top = max ?? Math.max(1, ...items.map((i) => i.value));
  return (
    <ul className="mx-barlist" aria-label={label}>
      {items.map((i) => (
        <li key={i.id} data-link={onSelect ? "" : undefined} data-selected={selected === i.id ? "true" : undefined} title={i.title ?? `${i.label}: ${i.display ?? i.value}`}>
          <span className="mx-barlist-l">{onSelect ? <button type="button" className="mx-hit" aria-pressed={selected === i.id} onClick={() => onSelect(i.id)}>{i.label}</button> : i.label}</span>
          <span className="mx-barlist-v">{i.display ?? i.value}</span>
          <span className="mx-bar"><span data-sev={i.sev} style={{ inlineSize: `${Math.max(0, Math.min(100, (i.value / top) * 100))}%` }} /></span>
        </li>
      ))}
    </ul>
  );
}

/** A waterfall on the bar list: each step's bar starts where the previous one ended, so the steps add up to the total row. */
export function Waterfall({ items, label, total }: { items: BarItem[]; label: string; total?: { label: string; display: string } }) {
  const sum = items.reduce((a, i) => a + Math.abs(i.value), 0) || 1;
  const starts = items.map((_, n) => items.slice(0, n).reduce((a, i) => a + Math.abs(i.value), 0));
  return (
    <ul className="mx-barlist" data-kind="waterfall" aria-label={label}>
      {items.map((i, n) => {
        const from = starts[n];
        return (
          <li key={i.id} title={i.title ?? `${i.label}: ${i.display ?? i.value}`}>
            <span className="mx-barlist-l">{i.label}</span>
            <span className="mx-barlist-v">{i.display ?? i.value}</span>
            <span className="mx-bar"><span data-sev={i.sev} style={{ marginInlineStart: `${(from / sum) * 100}%`, inlineSize: `${(Math.abs(i.value) / sum) * 100}%` }} /></span>
          </li>
        );
      })}
      {total ? (
        <li data-total="">
          <span className="mx-barlist-l"><strong>{total.label}</strong></span>
          <span className="mx-barlist-v"><strong>{total.display}</strong></span>
          <span className="mx-bar"><span data-k="actual" style={{ inlineSize: "100%" }} /></span>
        </li>
      ) : null}
    </ul>
  );
}
