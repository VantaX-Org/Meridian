"use client";

import Link from "next/link";
import { createContext, useContext, type ReactNode } from "react";
import { t } from "@/lib/v2/i18n";
import { Breadcrumbs, type Crumb } from "./Breadcrumbs";

/** Facts the shell adds to every meta row (scope and data moment), after the screen's own. */
export const PageMetaDefaults = createContext<ReactNode[]>([]);

/**
 * Page header. Top to bottom: trail (under 64rem only, the section bar carries it above that), title with status and actions,
 * meta row (which data, which moment), stepper slot, tabs slot. The trail is the one way back: `back` shows only on a page with no trail.
 */
export function PageHeader({ variant, visual, title, context, actions, back, crumbs, status, meta, stepper, tabs, lead }: {
  title: string; context?: ReactNode; lead?: ReactNode; actions?: ReactNode; back?: { href: string; label: string };
  /** "stage" draws the header on the ink stage with a display title; `visual` fills the right of it (a score, a ring, a chart). */
  variant?: "stage"; visual?: ReactNode;
  crumbs?: Crumb[]; status?: ReactNode; meta?: ReactNode[]; stepper?: ReactNode; tabs?: ReactNode;
}) {
  const shell = useContext(PageMetaDefaults);
  const facts = [...(meta ?? []), ...shell].filter((m) => m !== null && m !== undefined && m !== false && m !== "").slice(0, 5);
  return (
    <header className="mx-head" data-variant={variant}>
      {crumbs?.length ? <div className="mx-page-crumbs" data-testid="page-crumbs"><Breadcrumbs items={crumbs} label={t("Breadcrumb")} collapsedLabel={t("Hidden levels")} /></div> : null}
      <div className="mx-head-row">
        <div className="mx-head-t">
          {back && !crumbs?.length ? <Link href={back.href} className="mx-back">{back.label}</Link> : null}
          <h1 className="mx-h1">{title}{status ? <span className="mx-head-status">{status}</span> : null}</h1>
          {context ? <p className="mx-muted">{context}</p> : null}
        </div>
        {visual ? <div className="mx-head-visual">{visual}</div> : null}
        {actions ? <div className="mx-head-actions">{actions}</div> : null}
      </div>
      {lead ? <p className="mx-head-lead">{lead}</p> : null}
      {facts.length ? <ul className="mx-head-meta">{facts.map((m, i) => <li key={i}>{m}</li>)}</ul> : null}
      {stepper ? <div className="mx-head-stepper">{stepper}</div> : null}
      {tabs ? <div className="mx-head-tabs">{tabs}</div> : null}
    </header>
  );
}
