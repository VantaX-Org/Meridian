"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { t } from "@/lib/v2/i18n";
import "./SetupHead.css";

export type SetupTab = "systems" | "runs" | "rules" | "process" | "scoring" | "people" | "help";

const TABS: { id: SetupTab; href: string; label: () => string; tip: () => string }[] = [
  { id: "systems", href: "/s", label: () => t("Systems"), tip: () => t("The SAP and SuccessFactors systems Meridian reads from") },
  { id: "runs", href: "/runs", label: () => t("Extract runs"), tip: () => t("Pull data, watch pulls and schedule them") },
  { id: "rules", href: "/rules", label: () => t("Rules"), tip: () => t("The rules that check your data") },
  { id: "process", href: "/setup/process", label: () => t("Process designer"), tip: () => t("How each process runs in SAP and the version you design") },
  { id: "scoring", href: "/setup/scoring", label: () => t("Scoring and gates"), tip: () => t("What the score counts and where the gates sit") },
  { id: "people", href: "/people", label: () => t("People and licence"), tip: () => t("Who can sign in, what each role may do, and the licence") },
  { id: "help", href: "/help", label: () => t("Help"), tip: () => t("Videos, guides and what is new") },
];

/** The Setup sub-tab strip shared by the seven Setup screens. */
export function SetupTabs({ at }: { at: SetupTab }) {
  const fx = useFixture();
  return (
    <nav className="su-tabs" aria-label={t("Setup")}>
      {TABS.map((x) => (
        <Link key={x.id} href={withFixture(x.href, fx)} className="su-tab" title={x.tip()} aria-current={x.id === at ? "page" : undefined}>{x.label()}</Link>
      ))}
    </nav>
  );
}

/** Setup screen head: sub-tabs, crumb, a sentence headline made from live data, a lead line and the screen's actions. */
export function SetupHead({ at, crumb, headline, lead, actions }: { at: SetupTab; crumb: string; headline: string; lead?: ReactNode; actions?: ReactNode }) {
  return (
    <>
      <SetupTabs at={at} />
      <header className="su-head">
        <p className="su-crumb">{t("Setup")} <span aria-hidden="true">/</span> {crumb}</p>
        <div className="su-head-row">
          <h1 className="su-h1">{headline}</h1>
          {actions ? <div className="su-row">{actions}</div> : null}
        </div>
        {lead ? <p className="su-lead">{lead}</p> : null}
      </header>
    </>
  );
}
