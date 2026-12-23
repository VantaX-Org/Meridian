"use client";

import { useQuery } from "@tanstack/react-query";
import { getRulePrecision, type PrecisionState } from "@/lib/api/v2/rule-precision";
import { useFixture } from "@/lib/api/v2/fixture";
import { t } from "@/lib/v2/i18n";
import { Badge } from "@/ui/kit";

/** The rules that are advisory now: still run, not counted in the score. An annotation, so a failed read shows none. */
export function useAdvisorySet(): Set<string> {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["v2", "advisory-rules", fx], queryFn: () => getRulePrecision({ state: "advisory", limit: 500 }), staleTime: 30000 });
  return new Set((q.data?.items ?? []).map((r) => r.check_id));
}

/** The chip every rule row shows when the rule is advisory. */
export function AdvisoryChip() {
  return <span title={t("Below the agreed precision floor. Shown for review, not counted in the score.")}><Badge tone="neutral">{t("Advisory")}</Badge></span>;
}

export const stateLabel = (s: PrecisionState): string =>
  s === "measured" ? t("Measured") : s === "unrated" ? t("Needs more reviews") : s === "proposed" ? t("Proposed") : s === "advisory" ? t("Advisory") : t("Shadow");
