import type { CSSProperties } from "react";
import { ObjectCard, type CycleStep, type ObjectCardData, type ObjectCardLabels } from "./ObjectCard";

export const CYCLE_COLUMNS: CycleStep[] = [1, 2, 3, 4, 5, 6];

/** Six fixed columns: Pull, Export to Excel, Fix, Import, Score, Load. Each object card sits in the column of its step. */
export function CycleBoard({ names, objects, label, columnLabel, cardLabels, onAction, emptyLabel, movedModule, cardHref }: {
  names: [string, string, string, string, string, string]; objects: ObjectCardData[]; label: string;
  columnLabel: (step: CycleStep, name: string, count: number) => string;
  cardLabels: (d: ObjectCardData) => ObjectCardLabels; onAction?: (d: ObjectCardData) => void; emptyLabel: string; movedModule?: string;
  /** The object page for a card; makes the whole card a link. */
  cardHref?: (d: ObjectCardData) => string | undefined;
}) {
  return (
    <div className="mx-cycle" role="group" aria-label={label}>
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
            )) : <p className="mx-muted mx-cycle-e">{emptyLabel}</p>}
          </section>
        );
      })}
    </div>
  );
}
