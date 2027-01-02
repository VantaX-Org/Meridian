"use client";

import { createContext, useContext, type ReactNode } from "react";

/** The heading level of a card title: 2 on a page, 3 inside a section that has its own h2. */
export const CardLevel = createContext<2 | 3>(2);

/** A titled surface. `action` sits at the end of the title row. */
/** `id`: the card is a place on the page a link or a stepper jumps to; it takes the focus when jumped to. */
export function Card({ title, sub, action, children, className, id }: { title: string; sub?: string; action?: ReactNode; children: ReactNode; className?: string; id?: string }) {
  const H = useContext(CardLevel) === 3 ? "h3" : "h2";
  return (
    <section id={id} tabIndex={id ? -1 : undefined} className={`mx-card ${className ?? ""}`} aria-label={title}>
      <div className="mx-card-h">
        <div>
          <H className="mx-card-t">{title}</H>
          {sub ? <p className="mx-card-s">{sub}</p> : null}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}
