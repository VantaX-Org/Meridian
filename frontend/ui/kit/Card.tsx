import type { ReactNode } from "react";

/** A titled surface. `action` sits at the end of the title row. */
/** `id`: the card is a place on the page a link or a stepper jumps to; it takes the focus when jumped to. */
export function Card({ title, sub, action, children, className, id }: { title: string; sub?: string; action?: ReactNode; children: ReactNode; className?: string; id?: string }) {
  return (
    <section id={id} tabIndex={id ? -1 : undefined} className={`mx-card ${className ?? ""}`} aria-label={title}>
      <div className="mx-card-h">
        <div>
          <h2 className="mx-card-t">{title}</h2>
          {sub ? <p className="mx-card-s">{sub}</p> : null}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}
