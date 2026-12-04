import Link from "next/link";
import type { ReactNode } from "react";
import { Badge, type BadgeTone } from "./Badge";
import { Button } from "./Button";
import { FieldChip } from "./FieldChip";
import "./lanes.css";

export interface LaneCard {
  id: string;
  title: string;
  href?: string;
  /** The code behind the card (module, anchor table), always shown with its text. */
  code?: { code: string; description?: string };
  /** Big number on the card, already formatted. `band` colours it (target, warning, critical). */
  value?: { text: string; unit?: string; band?: "target" | "warning" | "critical" };
  badge?: { tone: BadgeTone; label: string };
  /** Short facts, one per line. */
  facts?: ReactNode[];
  action?: { label: string; href: string };
  /** Makes the title a toggle button (aria-pressed) that picks the card on this page instead of navigating. */
  onSelect?: () => void;
  selected?: boolean;
}

export interface Lane {
  id: string;
  label: string;
  /** What being in this lane means, shown under the heading. */
  hint?: string;
  /** Tone of the lane in the share bar. */
  tone: BadgeTone;
  cards: LaneCard[];
}

/**
 * Flowboard lanes: one column per stage, one card per object in the column of its stage, and a share bar over the
 * columns so the split reads at a glance. Card actions are secondary: the page header keeps the one primary button.
 */
export function Lanes({ label, lanes, emptyLane }: { label: string; lanes: Lane[]; emptyLane: string }) {
  const total = lanes.reduce((n, l) => n + l.cards.length, 0);
  return (
    <div className="mx-lanes-wrap">
      {total > 0 && (
        <div className="mx-lanes-share" role="img" aria-label={`${label}: ${lanes.map((l) => `${l.label} ${l.cards.length}`).join(", ")}`}>
          {lanes.filter((l) => l.cards.length).map((l) => <span key={l.id} data-tone={l.tone} style={{ flexGrow: l.cards.length }} title={`${l.label}: ${l.cards.length}`} />)}
        </div>
      )}
      <div className="mx-lanes" role="list" aria-label={label} style={{ ["--mx-lanes-n" as string]: lanes.length }}>
        {lanes.map((l, i) => (
          <section key={l.id} className="mx-lane" role="listitem" aria-label={l.label} data-tone={l.tone}>
            <h2 className="mx-lane-h"><span className="mx-lane-n">{i + 1}</span>{l.label}<span className="mx-lane-c mx-num">{l.cards.length}</span></h2>
            {l.hint ? <p className="mx-lane-hint">{l.hint}</p> : null}
            {l.cards.length === 0 ? <p className="mx-lane-empty">{emptyLane}</p> : l.cards.map((c) => (
              <article key={c.id} className="mx-lane-card" data-selected={c.selected ? "" : undefined}>
                <h3>{c.onSelect ? <button type="button" className="mx-lane-pick" aria-pressed={!!c.selected} onClick={c.onSelect}>{c.title}</button> : c.href ? <Link href={c.href}>{c.title}</Link> : c.title}</h3>
                {c.code ? <FieldChip code={c.code.code} description={c.code.description} /> : null}
                {c.value ? <p className="mx-lane-v"><span className="mx-num" data-band={c.value.band}>{c.value.text}</span>{c.value.unit ? ` ${c.value.unit}` : null}</p> : null}
                {c.badge ? <Badge tone={c.badge.tone}>{c.badge.label}</Badge> : null}
                {c.facts?.length ? <ul className="mx-lane-facts">{c.facts.map((f, k) => <li key={k}>{f}</li>)}</ul> : null}
                {c.action ? <Button href={c.action.href}>{c.action.label}</Button> : null}
              </article>
            ))}
          </section>
        ))}
      </div>
    </div>
  );
}
