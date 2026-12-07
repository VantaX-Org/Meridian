"use client";

/** Design D top of Monitor: a sentence headline, what came back after a clean, the open alerts and the Aletheia card. */
import { getBackAfterClean } from "@/lib/api/remediation";
import { getLearnedMonitors } from "@/lib/api/v2/learned-monitors";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { BarList, Button, Card, DAsk, DGrid, EmptyState, FieldChip, SeverityPill, useAletheiaScope } from "@/ui/kit";
import { MonitorDepth } from "./MonitorDepth";
import { Mod, day, n0, sevLabel, sevOf, useQ } from "./shared";

export function useMonitorHeadline() {
  const back = useQ("monitor-d-back", () => getBackAfterClean(12));
  const mon = useQ("monitor-d-breaks", getLearnedMonitors);
  const weeks = back.data?.weeks ?? [];
  const backN = weeks.reduce((a, w) => a + w.back, 0);
  const open = mon.data?.breaks.length ?? 0;
  const ready = !!back.data && !!mon.data;
  const headline = !ready ? t("Monitor")
    : t("{a} open alerts. {b} cleaned records came back in the last 12 weeks.", { a: n0(open), b: n0(backN) });
  return { headline, back, mon, weeks, backN };
}

export function MonitorD({ scope, mon, weeks }: { scope: string } & Pick<ReturnType<typeof useMonitorHeadline>, "mon" | "weeks">) {
  useInterfaceLang();
  const breaks = mon.data?.breaks ?? [];
  useAletheiaScope({
    key: "monitor/d", label: t("Asking about the monitor"),
    suggestions: [t("Which break matters most?"), t("Is anything coming back after a clean?")],
    answer: (p) => {
      if (p === t("Which break matters most?")) {
        const b = breaks[0];
        return b ? { text: t("{n} open alerts. The first is {r}.", { n: breaks.length, r: b.subject_description ?? b.subject_code ?? b.module }), evidence: breaks.slice(0, 3).map((x) => `${x.module} ${x.subject_code}`) } : { text: t("No alert is open."), evidence: [] };
      }
      if (p === t("Is anything coming back after a clean?")) {
        const n = weeks.reduce((a, w) => a + w.back, 0);
        return { text: t("{n} cleaned records came back in the last 12 weeks.", { n }), evidence: [] };
      }
      return null;
    },
  });
  return (
    <DGrid>
      <Card title={t("Back after clean")} sub={t("Cleaned records that failed again, per week")}>
        {weeks.length === 0 ? <EmptyState heading={t("Nothing came back")} body={t("Records that fail again after a clean appear here.")} /> : (
          <BarList label={t("Records back after a clean, per week")} items={weeks.map((w) => ({ id: w.week, label: day(w.week), value: w.back, display: `${n0(w.back)} / ${n0(w.fixed)}` }))} />
        )}
        <Button variant="secondary" href="/monitor?view=after-clean" title={t("Open the records that came back")}>{t("Open the records")}</Button>
      </Card>
      <Card title={t("Alerts")} sub={t("{n} open", { n: breaks.length })}>
        {mon.isError ? <EmptyState heading={t("Alerts could not be loaded")} body={t("Try again later.")} /> : breaks.length === 0 ? <EmptyState heading={t("No alert is open")} body={t("A break outside the usual range appears here.")} /> : (
          <ul className="mx-ld-order">
            {breaks.slice(0, 5).map((b) => (
              <li key={b.id}>
                <SeverityPill sev={sevOf(b.severity)} label={sevLabel(b.severity)} />
                <span><Mod code={b.module} /> {b.subject_code ? <FieldChip code={b.subject_code} description={b.subject_description ?? undefined} /> : null}</span>
                <span />
              </li>
            ))}
          </ul>
        )}
      </Card>
      <DAsk scope={scope} />
      <MonitorDepth />
    </DGrid>
  );
}
