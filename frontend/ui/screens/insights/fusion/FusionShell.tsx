"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { exportGrid } from "@/lib/api/v2/roles";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { ExportMenu } from "@/ui/kit";
import { useHref } from "../../load/common";
import "./fusion.css";

/** The Insights sub-navigation of design D: findings, analytics and reports. */
export function FusionNav() {
  useInterfaceLang();
  const href = useHref();
  const path = usePathname() ?? "";
  const items = [
    { to: "/insights", label: t("Findings and causes"), tip: t("Open the findings and their causes") },
    { to: "/insights/analytics", label: t("Analytics"), tip: t("Open the score, forecast and rule analytics") },
    { to: "/reports", label: t("Reports"), tip: t("Open the report library") },
  ];
  const on = (to: string) => (to === "/insights" ? path === "/insights" : path.startsWith(to));
  return (
    <nav className="fx-sub" aria-label={t("Insights sections")}>
      {items.map((i) => <Link key={i.to} href={href(i.to)} title={i.tip} aria-current={on(i.to) ? "page" : undefined}>{i.label}</Link>)}
    </nav>
  );
}

/** Eyebrow, sentence headline and lead of one Insights screen. */
export function FusionHead({ eyebrow, title, lead }: { eyebrow: string; title: string; lead?: ReactNode }) {
  return (
    <header>
      <p className="fx-eyebrow">{eyebrow}</p>
      <h1 className="fx-h1">{title}</h1>
      {lead ? <p className="fx-lead">{lead}</p> : null}
    </header>
  );
}

export function FusionPage({ children }: { children: ReactNode }) {
  return <div className="fx-page"><FusionNav />{children}</div>;
}

/** Export view for a card that draws its rows as bars or tiles: the cell text exactly as shown, through the same exportGrid as Tbl. `id` is a stable id, never translated text. */
export function FxExport({ id, title, columns, rows }: { id: string; title: string; columns: { key: string; header: string }[]; rows: Record<string, string | number | null>[] }) {
  if (rows.length < 2) return null;
  return <ExportMenu label={t("Export view")} formats={[{ id: "xlsx", label: "XLSX" }]} count={rows.length}
    onExport={() => exportGrid({ title: title.slice(0, 80), route: `insights-${id}`, columns, rows, total: rows.length })} />;
}

/** A titled card with an optional action in the title row and a one-line sub title. */
export function FxCard({ title, sub, action, children }: { title: string; sub?: ReactNode; action?: ReactNode; children: ReactNode }) {
  return (
    <section className="fx-card" aria-label={title}>
      <header><h2>{title}</h2>{action}</header>
      {sub ? <p className="fx-sub-t">{sub}</p> : null}
      {children}
    </section>
  );
}
