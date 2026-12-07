import Link from "next/link";
import { RailIcon } from "./RailIcon";

export interface MobileTab { id: string; label: string; href: string; icon: string; active?: boolean; count?: number }

/** The Noon line phone bar: Home, Findings, Approve, Aletheia. Ink bar, lime for the current item. Shown on phones only by CSS. */
export function MobileTabBar({ tabs, label }: { tabs: MobileTab[]; label: string }) {
  return (
    <nav className="mx-mtabs" aria-label={label}>
      {tabs.map((x) => (
        <Link key={x.id} href={x.href} className="mx-mtabs-i" title={x.label} aria-current={x.active ? "page" : undefined}>
          <RailIcon name={x.icon} size={20} />
          <span>{x.label}</span>
          {x.count ? <b className="mx-mtabs-n">{x.count > 99 ? "99+" : x.count}</b> : null}
        </Link>
      ))}
    </nav>
  );
}
