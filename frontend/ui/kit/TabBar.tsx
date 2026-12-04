import Link from "next/link";
import { useState } from "react";
import type { ShellMenuItem, ShellSection } from "./AppShell";

/** Phone navigation: Home, Objects, Clean, Monitor and More at the foot of the screen. More opens Load, Insights and Setup. Shown below 720 points by CSS. */
export function TabBar({ tabs, more, label }: { tabs: ShellSection[]; more: { label: string; items: ShellMenuItem[] }; label: string }) {
  const [open, setOpen] = useState(false);
  return (
    <nav className="mx-tabbar" aria-label={label}>
      {tabs.map((t) => <Link key={t.id} href={t.href} className="mx-tabbar-i" aria-current={t.active ? "page" : undefined}>{t.label}</Link>)}
      <button type="button" className="mx-tabbar-i" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((v) => !v)}>{more.label}</button>
      {open ? (
        <div className="mx-menu mx-tabbar-m" role="menu" aria-label={more.label}>
          {more.items.map((m) => m.href
            ? <Link key={m.id} href={m.href} role="menuitem" className="mx-menuitem" onClick={() => setOpen(false)}>{m.label}</Link>
            : <button key={m.id} type="button" role="menuitem" className="mx-menuitem" onClick={() => { setOpen(false); m.onClick?.(); }}>{m.label}</button>)}
        </div>
      ) : null}
    </nav>
  );
}
