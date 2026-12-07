import Link from "next/link";
import { useState } from "react";
import type { ShellMenuItem, ShellSection } from "./AppShell";

export interface TabBarProps { tabs: ShellSection[]; more: { label: string; items: ShellMenuItem[]; active?: boolean }; label: string }

/** Phone bar items: Home, Objects, Clean, Load, then More. Monitor and every other place sit in More, and More is current whenever no tab is. */
export function phoneTabs(sections: ShellSection[], moreItems: ShellMenuItem[], label: string, moreLabel: string): TabBarProps {
  const lower = (s: ShellSection) => ["monitor", "insights", "setup"].includes(s.id);
  const tabs = sections.filter((s) => !lower(s));
  const rest: ShellMenuItem[] = sections.filter(lower).map(({ id, label: l, href }) => ({ id, label: l, href }));
  return { label, tabs, more: { label: moreLabel, items: [...rest, ...moreItems], active: !tabs.some((s) => s.active) } };
}

/** Phone navigation at the foot of the screen. Shown below 720 points by CSS. */
export function TabBar({ tabs, more, label }: TabBarProps) {
  const [open, setOpen] = useState(false);
  return (
    <nav className="mx-tabbar" aria-label={label}>
      {tabs.map((t) => <Link key={t.id} href={t.href} className="mx-tabbar-i" aria-current={t.active ? "page" : undefined}>{t.label}</Link>)}
      <button type="button" className="mx-tabbar-i" aria-haspopup="menu" aria-expanded={open} aria-current={more.active ? "page" : undefined} onClick={() => setOpen((v) => !v)}>{more.label}</button>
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
