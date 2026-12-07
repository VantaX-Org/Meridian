"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { RailIcon } from "./RailIcon";
import type { ShellMenuItem } from "./AppShell";

export interface MobileTab { id: string; label: string; href: string; icon: string; active?: boolean; count?: number | null }
export interface MobileTabBarProps { tabs: MobileTab[]; label: string; more?: { label: string; items: ShellMenuItem[]; active?: boolean } }

/** The Noon line phone bar: Home, Findings, Approve, Aletheia, then More. Ink bar, lime for the current item. Shown on phones only by CSS. */
export function MobileTabBar({ tabs, label, more }: MobileTabBarProps) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [open]);
  return (
    <nav className="mx-mtabs" aria-label={label}>
      {tabs.map((x) => (
        <Link key={x.id} href={x.href} className="mx-mtabs-i" title={x.label} aria-current={x.active ? "page" : undefined}>
          <RailIcon name={x.icon} size={20} />
          <span>{x.label}</span>
          {x.count ? <b className="mx-mtabs-n">{x.count > 99 ? "99+" : x.count}</b> : null}
        </Link>
      ))}
      {more ? (
        <button type="button" className="mx-mtabs-i" title={more.label} aria-haspopup="menu" aria-expanded={open} aria-current={more.active ? "page" : undefined} onClick={() => setOpen((v) => !v)}>
          <RailIcon name="gear" size={20} />
          <span>{more.label}</span>
        </button>
      ) : null}
      {more && open ? <div className="mx-mtabs-scrim" aria-hidden="true" onClick={() => setOpen(false)} /> : null}
      {more && open ? (
        <div className="mx-mtabs-m" role="menu" aria-label={more.label}>
          {more.items.map((m) => m.href
            ? <Link key={m.id} href={m.href} role="menuitem" className="mx-mtabs-mi" onClick={() => setOpen(false)}>{m.label}</Link>
            : <button key={m.id} type="button" role="menuitem" className="mx-mtabs-mi" onClick={() => { setOpen(false); m.onClick?.(); }}>{m.label}</button>)}
        </div>
      ) : null}
    </nav>
  );
}
