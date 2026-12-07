"use client";

import { fixed } from "@/lib/v2/format";
import { useScoring } from "@/lib/v2/admin-queries";
import { useV2Session } from "@/lib/v2/hooks";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Button, EmptyState, Skeleton } from "@/ui/kit";
import { SetupHead } from "@/ui/screens/setup/SetupHead";
import { Scoring } from "@/ui/screens/admin/access/Scoring";

const sum = (o: object) => (Object.values(o) as number[]).reduce((a, b) => a + b, 0);

/** Setup, scoring and gates: the weights behind every score and the bands each dimension is judged by. Needs manage_settings or view. */
export function ScoringGates() {
  useInterfaceLang();
  const me = useV2Session();
  const sc = useScoring();
  const allowed = me.can("manage_settings") || me.can("view");
  if (!allowed) return <EmptyState heading={t("You do not have access to {section}", { section: t("Scoring and gates") })} body={t("Ask a tenant administrator for access.")} />;
  const d = sc.data;
  return (
    <div className="mx-col">
      <SetupHead at="scoring" crumb={t("Scoring and gates")}
        headline={d ? t("A score of {target} is on target, {warning} is a warning and {critical} is critical.", { ...d.thresholds }) : t("Loading the scoring rules.")}
        lead={d ? t("The dimension weights add up to {n}. Change a weight or a gate and every new score uses it.", { n: fixed(sum(d.dimension_weights), 2) }) : undefined}
        actions={<Button href="/rules" title={t("Open the rule library")}>{t("Open the rules")}</Button>} />
      {sc.isLoading ? <Skeleton lines={6} label={t("Loading the scoring rules.")} /> : <Scoring bare />}
    </div>
  );
}
