"use client";
import Link from "next/link";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { PageHeader } from "@/ui/kit";
import { boardCount, cycleSteps, journeys } from "./journeys";
import "./journeymap.css";

/** Every screen in Meridian as journeys. The first box of a row is where a person comes in, every other box opens a real screen. */
export function JourneyMap() {
  useInterfaceLang();
  const JOURNEYS = journeys();
  return (
    <>
      <PageHeader
        title={t("{journeys} journeys, {boards} boards. Every screen is one step from the clean cycle.", { journeys: JOURNEYS.length - 1, boards: boardCount(JOURNEYS) })}
        context={t("Map, every screen")}
        crumbs={[{ label: t("Journey map") }]}
        lead={t("Read each row left to right. The first box is where a person comes in. Every other box opens its board. The six cycle steps are marked on the screens that carry them.")}
      />
      <div className="mx-jm-cycle" role="list" aria-label={t("The clean cycle")}>
        <span>{t("The clean cycle")}</span>
        {cycleSteps().map((s, i) => <span key={s} role="listitem" className="mx-jm-chip"><b>{i + 1}</b> {s}</span>)}
      </div>
      {JOURNEYS.map((j) => (
        <section key={j.id} className="mx-jm-row" aria-label={j.title}>
          <h2>{j.title}<span>{j.who}</span></h2>
          <ol className="mx-jm-flow">
            <li>
              <div className="mx-jm-from"><small>{t("Comes in from")}</small>{j.from}</div>
              <span className="mx-jm-arrow" aria-hidden="true">→</span>
            </li>
            {j.stops.map((s, i) => (
              <li key={s.id}>
                <Link href={s.href} className="mx-jm-stop" title={t("Open {screen}", { screen: s.title })}>
                  <strong>{s.title}</strong>{s.note}{s.steps ? <><br /><em>{s.steps}</em></> : null}
                </Link>
                {i < j.stops.length - 1 ? <span className="mx-jm-arrow" aria-hidden="true">→</span> : null}
              </li>
            ))}
          </ol>
        </section>
      ))}
    </>
  );
}
