import "./screentabs.css";
import Link from "next/link";

export interface ScreenTab { id: string; label: string; href: string | null; title: string }

/** The sub-tab strip under the top navigation (All objects, Object detail, Paired run). A tab without a target is shown disabled and its title says why. */
export function ScreenTabs({ tabs, active, label }: { tabs: ScreenTab[]; active: string; label: string }) {
  return (
    <nav className="mx-stabs" aria-label={label}>
      {tabs.map((tb) => tb.href && tb.id !== active
        ? <Link key={tb.id} href={tb.href} className="mx-stab" title={tb.title}>{tb.label}</Link>
        : <span key={tb.id} className="mx-stab" data-on={tb.id === active ? "" : undefined} aria-current={tb.id === active ? "page" : undefined} aria-disabled={tb.id === active ? undefined : "true"} title={tb.title}>{tb.label}</span>)}
    </nav>
  );
}
