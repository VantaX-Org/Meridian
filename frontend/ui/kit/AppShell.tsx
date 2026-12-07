"use client";

import { MobileTabBar, type MobileTabBarProps } from "./MobileTabBar";
import { TabBar, type TabBarProps } from "./TabBar";
import { Logo } from "./Logo";
import { RailIcon } from "./RailIcon";
import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";

export interface ShellSection { id: string; label: string; href: string; active?: boolean }
export interface RailItem { id: string; label: string; href: string; icon: string; active?: boolean; /** Open items for this place, from GET /shell/counts. */ count?: number | null }
export interface RailGroup { id: string; label: string; items: RailItem[] }
/** The Noon line rail: five groups on ink, plus the mentions badge shown in the command bar. */
export interface ShellRail { groups: RailGroup[]; mentions?: { label: string; href: string; count: number } }
export interface ShellMenuItem { id: string; label: string; href?: string; onClick?: () => void }

/** Top bar with sections and a user menu. No left menu. */
/** Two letters: first letters of the first and last word of the name, else the first two of the name or email. */
export function initials(name: string, email?: string): string {
  const words = (name || "").trim().split(/\s+/).filter(Boolean);
  const base = words.length > 1 ? `${words[0].charAt(0)}${words[words.length - 1].charAt(0)}` : (words[0] ?? email ?? "?").replace(/[^\p{L}\p{N}]/gu, "").slice(0, 2);
  return (base || "?").toUpperCase();
}

/** One bar: brand, sections with the current one underlined, source system with its environment pill, Ask Aletheia, and a compact account menu that also carries Jump to, health, inbox and the other places. */
export function AppShell({ rail, tabBar, mobileTabs, environment, menuExtra, prod, more, search, dock, sourceLabel, brand, sections, navLabel, skipLabel, skipNavLabel, user, userMenuLabel, menu, launcher, aside, banner, actions, children }: { /** Left ink rail with grouped places. With it, the top bar becomes the command bar and the sections row is not drawn. */ rail?: ShellRail; brand: string; sections: ShellSection[]; navLabel: string; skipLabel: string; skipNavLabel: string; user: { name: string; email?: string; meta?: string[] }; userMenuLabel: string; menu: ShellMenuItem[]; /** Violet Aletheia launcher in the top bar. */ launcher?: { label: string; onOpen: () => void }; /** Slot for the lazy AletheiaPanel. */ aside?: ReactNode; /** Lines under the top bar: offline, sandbox, view-as. */ banner?: ReactNode; /** Small controls before the launcher: health word, inbox. */ actions?: ReactNode; children: ReactNode; /** "Source system" caption before the environment pill. */ sourceLabel?: string; /** Environment pill. */ environment?: ReactNode; /** Extra block at the top of the account menu (phone: the switcher). */ menuExtra?: ReactNode; /** The selected system is production: a 2px stop-colour top edge on the global bar. */ prod?: boolean; /** Secondary destinations: a menu after the primary sections. */ more?: { label: string; items: ShellMenuItem[] }; /** Jump button that opens the command palette. */ search?: { label: string; hint: string; onOpen: () => void }; /** Aletheia dock at the foot of the screen. */ dock?: ReactNode; /** Phone variant: below 720 points the sections become a bottom tab bar. */ tabBar?: TabBarProps; /** The Noon line phone bar (four places and More); replaces tabBar when given. */ mobileTabs?: MobileTabBarProps }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open]);
  const [scrolled, setScrolled] = useState(false);
  useEffect(() => {
    const on = () => setScrolled(window.scrollY > 0);
    on();
    window.addEventListener("scroll", on, { passive: true });
    return () => window.removeEventListener("scroll", on);
  }, []);
  const initial = initials(user.name, user.email);
  return (
    <div className="mx-shell" data-tabs={tabBar || mobileTabs ? "" : undefined} data-rail={rail ? "" : undefined}>
      <nav aria-label={skipNavLabel} className="mx-skip"><a href="#nx-main">{skipLabel}</a></nav>
      <header className="mx-topbar" data-prod={prod ? "" : undefined} data-scrolled={scrolled ? "" : undefined}>
        {rail ? null : <Link href="/" className="mx-brand">{brand}</Link>}
        {rail ? null : (
          <nav aria-label={navLabel} className="mx-sections">
            {sections.map((s) => <Link key={s.id} href={s.href} className="mx-section" aria-current={s.active ? "page" : undefined}>{s.label}</Link>)}
          </nav>
        )}
        {rail && search ? (
          <button type="button" className="mx-cmd" title={search.label} onClick={search.onOpen}>
            <RailIcon name="search" size={17} /><span className="mx-cmd-l">{search.label}</span><kbd>{search.hint}</kbd>
          </button>
        ) : null}
        <span className="mx-grow" />
        {sourceLabel || environment ? <span className="mx-src">{sourceLabel ? <span>{sourceLabel}</span> : null}{environment}</span> : null}
        {launcher ? <button type="button" className="mx-btn mx-launcher" data-variant="secondary" title={launcher.label} onClick={launcher.onOpen}><svg aria-hidden="true" viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round"><path d="M2.5 3.5h11v7h-6l-3 2.5v-2.5h-2z" /></svg>{launcher.label}</button> : null}
        {rail?.mentions ? (
          <Link href={rail.mentions.href} className="mx-mentions" aria-label={rail.mentions.label} title={rail.mentions.label}>
            <RailIcon name="at" size={18} />{rail.mentions.count > 0 ? <span className="mx-badge-lime">{rail.mentions.count > 99 ? "99+" : rail.mentions.count}</span> : null}
          </Link>
        ) : null}
        <div className="mx-user" ref={ref}>
          <button type="button" className="mx-avatar" aria-label={userMenuLabel} title={userMenuLabel} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((v) => !v)}>{initial}</button>
          {open ? (
            <div className="mx-menu" role="menu">
              <p className="mx-menu-who"><strong>{user.name}</strong>{user.email ? <span className="mx-muted">{user.email}</span> : null}{(user.meta ?? []).map((m) => <span key={m} className="mx-muted">{m}</span>)}</p>
              {menuExtra ? <div className="mx-menu-extra">{menuExtra}</div> : null}
              {actions ? <div className="mx-menu-extra mx-menu-actions">{actions}</div> : null}
              {search ? <button type="button" role="menuitem" className="mx-menuitem mx-jump" title={search.label} onClick={() => { setOpen(false); search.onOpen(); }}>{search.label}<kbd>{search.hint}</kbd></button> : null}
              {menu.map((m) => m.href
                ? <Link key={m.id} href={m.href} role="menuitem" className="mx-menuitem" onClick={() => setOpen(false)}>{m.label}</Link>
                : <button key={m.id} type="button" role="menuitem" className="mx-menuitem" onClick={() => { setOpen(false); m.onClick?.(); }}>{m.label}</button>)}
              {more ? (
                <div className="mx-menu-group" role="group" aria-label={more.label}>
                  <p className="mx-menu-h">{more.label}</p>
                  {more.items.map((m) => m.href
                    ? <Link key={m.id} href={m.href} role="menuitem" className="mx-menuitem" onClick={() => setOpen(false)}>{m.label}</Link>
                    : <button key={m.id} type="button" role="menuitem" className="mx-menuitem" onClick={() => { setOpen(false); m.onClick?.(); }}>{m.label}</button>)}
                </div>
              ) : null}
            </div>
          ) : null}
        </div>
      </header>
      {rail ? (
        <aside className="mx-rail">
          <Link href="/" className="mx-rail-brand" title={brand}><Logo name={brand} size={26} /></Link>
          <nav aria-label={navLabel} className="mx-rail-nav">
            {rail.groups.map((g) => (
              <div key={g.id} role="group" aria-label={g.label} className="mx-rail-group">
                <p className="mx-rail-h">{g.label}</p>
                {g.items.map((i) => (
                  <Link key={i.id} href={i.href} className="mx-rail-item" aria-current={i.active ? "page" : undefined}>
                    <RailIcon name={i.icon} size={17} /><span>{i.label}</span>
                    {i.count ? <span className="mx-rail-n">{i.count.toLocaleString("en-GB")}</span> : null}
                  </Link>
                ))}
              </div>
            ))}
          </nav>
        </aside>
      ) : null}
      {banner}
      <main id="nx-main" tabIndex={-1} className="mx-main">{children}</main>
      {aside}
      {dock}
      {mobileTabs ? <MobileTabBar {...mobileTabs} /> : tabBar ? <TabBar {...tabBar} /> : null}
    </div>
  );
}
