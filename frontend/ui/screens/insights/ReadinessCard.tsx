"use client";

/** Which objects will miss the next mock, by wave, from the readiness forecast. Dates are records closed per calendar week, never per person. */
import Link from "next/link";
import { getReadinessInsights, type InsightsWave } from "@/lib/api/v2/readiness-forecast";
import { useHref } from "@/ui/screens/load/common";
import { stageName, statusText, statusTone } from "@/ui/screens/load/forecastText";
import { t } from "@/lib/v2/i18n";
import { formatDate } from "@/lib/format";
import { Badge, Card } from "@/ui/kit";
import { Gate, Mod, Tbl, useQ } from "./shared";

export function ReadinessCard() {
  const q = useQ("readiness-forecast", getReadinessInsights);
  const href = useHref();
  const waves = q.data?.waves ?? [];
  const missing = waves.filter((w) => w.missing.length);
  return (
    <Card title={t("Objects that will miss the next mock")} sub={t("From the work closed and arriving each week")}>
      <Gate q={q} empty={missing.length === 0} emptyHeading={waves.length ? t("No object will miss its next mock") : t("No wave to forecast")} emptyBody={waves.length ? t("Every object is on track or has no deadline yet.") : t("A forecast needs a wave with a readiness snapshot.")}>
        <Tbl<InsightsWave> id="readiness-forecast" label={t("Objects that will miss the next mock")} rows={missing} rowKey={(w) => w.wave_id} cols={[
          { key: "w", label: t("Wave"), render: (w) => <Link href={href(`/load/waves/${w.wave_id}`)}>{w.name}</Link> },
          { key: "d", label: t("Deadline"), render: (w) => (w.deadline ? `${stageName(w.deadline.stage)}, ${formatDate(w.deadline.date, "date")}` : t("n/a")) },
          { key: "o", label: t("Objects"), render: (w) => w.missing.map((m) => <span key={m.module}><Mod code={m.module} /> <Badge tone={statusTone(m.status)}>{statusText(m.status, w.deadline?.stage)}</Badge> </span>) },
        ]} />
      </Gate>
    </Card>
  );
}
