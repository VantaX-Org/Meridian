"use client";

import Link from "next/link";
import { t } from "@/lib/v2/i18n";
import { Button, StageScore, type StageDot } from "@/ui/kit";
import "./mobile.css";

export interface MobileObject { id: string; name: string; score: number | null; tone: StageDot["tone"]; href: string }
export interface MobileLead { title: string; sub: string; cta: string; href: string; tip: string }

const toneText = (tone: StageDot["tone"]): string => (tone === "go" ? t("Ready") : tone === "watch" ? t("Close") : tone === "stop" ? t("Not ready") : t("Not scored yet"));

/** Phone home: the portfolio score and the one next action first, then every object worst first. All values come from the portfolio and attention reads. */
export function MobileHome({ title, mean, scored, field, lead, objects }: { title: string; mean: number | null; scored: number; field: StageDot[]; lead: MobileLead | null; objects: MobileObject[] }) {
  return (
    <div className="mx-m" data-testid="mobile-home">
      <section className="mx-m-hero" aria-label={t("Portfolio score")}>
        <StageScore value={mean} label={t("Portfolio score")} naLabel={t("n/a")} caption={t("Average of {n} scored objects", { n: scored })} field={field} fieldLabel={t("Every object, coloured by its gate")} />
        <h1 className="mx-m-title">{title}</h1>
        {lead ? (
          <>
            <p className="mx-muted">{lead.title}{lead.sub ? `. ${lead.sub}` : ""}</p>
            <Button variant="primary" size="xl" href={lead.href} title={lead.tip}>{lead.cta}</Button>
          </>
        ) : <p className="mx-muted">{t("Nothing needs you right now.")}</p>}
      </section>
      <section aria-label={t("Objects, worst first")}>
        <ul className="mx-m-list">
          {objects.map((o) => (
            <li key={o.id}>
              <Link className="mx-m-row" href={o.href} title={t("Open {object}", { object: o.name })}>
                <span>{o.name}<span className="mx-m-row-s">{toneText(o.tone)}</span></span>
                <span className="mx-m-n">{o.score === null ? t("n/a") : Math.round(o.score)}</span>
              </Link>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
