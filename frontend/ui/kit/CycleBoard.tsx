"use client";

import { useRef, useState, type CSSProperties, type ReactNode } from "react";
import { ObjectCard, type CycleStep, type ObjectCardData, type ObjectCardLabels } from "./ObjectCard";

export const CYCLE_COLUMNS: CycleStep[] = [1, 2, 3, 4, 5, 6];

/**
 * Six fixed columns: Pull, Export to Excel, Fix, Import, Score, Load. Each object card sits in the column of its step.
 * An empty column keeps its recess and says why and what to do next (`empty`). Under 40rem the columns snap one at a time and a
 * six-dot indicator under the board shows the current step and jumps to a column.
 */
export function CycleBoard({ names, objects, label, columnLabel, cardLabels, onAction, empty, movedModule, cardHref, stepLabel }: {
  names: [string, string, string, string, string, string]; objects: ObjectCardData[]; label: string;
  columnLabel: (step: CycleStep, name: string, count: number) => string;
  cardLabels: (d: ObjectCardData) => ObjectCardLabels; onAction?: (d: ObjectCardData) => void;
  /** The reason a column is empty and the next action, already translated. */
  empty: (step: CycleStep, name: string) => ReactNode; movedModule?: string;
  /** The object page for a card; makes the whole card a link. */
  cardHref?: (d: ObjectCardData) => string | undefined;
  /** "Step 3 of 6, Fix" for the indicator dot. */
  stepLabel?: (step: CycleStep, name: string) => string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [cur, setCur] = useState(0);
  const onScroll = () => {
    const el = ref.current;
    if (!el || !el.children.length) return;
    const w = (el.children[0] as HTMLElement).getBoundingClientRect().width + 12;
    setCur(Math.max(0, Math.min(5, Math.round(el.scrollLeft / Math.max(1, w)))));
  };
  const jump = (i: number) => {
    const col = ref.current?.children[i] as HTMLElement | undefined;
    if (col && ref.current) ref.current.scrollTo({ left: col.offsetLeft - ref.current.offsetLeft, behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    setCur(i);
  };
  return (
    <div className="mx-cycle-wrap">
      <div className="mx-cycle" role="group" aria-label={label} ref={ref} onScroll={onScroll}>
        {CYCLE_COLUMNS.map((step) => {
          const here = objects.filter((o) => o.step === step);
          const name = names[step - 1];
          return (
            <section key={step} className="mx-cycle-col" data-step={step} aria-label={columnLabel(step, name, here.length)}>
              <header className="mx-cycle-h"><span className="mx-cycle-n mx-num">{step}</span><span className="mx-cycle-t">{name}</span><span className="mx-cycle-c mx-num">{here.length}</span></header>
              {here.length ? here.map((o, i) => (
                // --i staggers the enter animation (capped at 6 so long columns do not lag); reduced motion turns it off.
                <div key={o.module} className="mx-cycle-item" style={{ "--i": Math.min(i, 6) } as CSSProperties}>
                  <ObjectCard data={o} labels={cardLabels(o)} onAction={onAction} moved={o.module === movedModule} href={cardHref?.(o)} />
                </div>
              )) : <div className="mx-cycle-e">{empty(step, name)}</div>}
            </section>
          );
        })}
      </div>
      <div className="mx-cycle-dots">
        {CYCLE_COLUMNS.map((step, i) => (
          <button key={step} type="button" className="mx-cycle-dot" aria-current={i === cur ? "step" : undefined} aria-label={stepLabel ? stepLabel(step, names[i]) : `${step}, ${names[i]}`} onClick={() => jump(i)} />
        ))}
      </div>
    </div>
  );
}
