"use client";

import { useTopFixes } from "@/lib/v2/step9-queries";
import { useRuleText } from "@/lib/v2/sys-queries";
import { t } from "@/lib/v2/i18n";
import type { Verdict } from "@/lib/api/v2/types";
import { Card, DataTable, EmptyState, ErrorState, FieldChip, SeverityPill, Skeleton, type Column } from "@/ui/kit";
import type { TopFix } from "@/lib/api/v2/step9";
import { score, signed } from "@/ui/screens/object/format";
import { sevLabel, sevOf } from "@/ui/screens/insights/shared";

const VERDICT: Record<Verdict, () => string> = { go: () => t("Ready"), "at-risk": () => t("At risk"), "no-go": () => t("Blocked") };

/** The five rules whose fix lifts this object's score the most (GET /simulate/fix/top), each simulated on this run. */
export function TopFixesCard({ module, systemId, runId }: { module: string; systemId: string | null; runId: string | null }) {
  const q = useTopFixes(module, systemId, runId, Boolean(module));
  const ruleText = useRuleText();
  const cols: Column<TopFix>[] = [
    { key: "rule", label: t("Rule"), render: (r) => <FieldChip code={r.check_id} description={ruleText(r.check_id)} /> },
    { key: "sev", label: t("Severity"), render: (r) => <SeverityPill sev={sevOf(r.severity)} label={sevLabel(r.severity)} /> },
    { key: "fail", label: t("Failing records"), align: "end", sort: (r) => r.failing, render: (r) => <span className="mx-num">{r.failing}</span> },
    { key: "after", label: t("Score after fix"), align: "end", render: (r) => <span className="mx-num">{r.after_score === null ? "-" : score(r.after_score)}</span> },
    { key: "delta", label: t("Gain"), align: "end", sort: (r) => r.delta ?? 0, render: (r) => <span className="mx-num">{r.delta === null ? "-" : signed(r.delta)}</span> },
    { key: "verdict", label: t("Verdict after fix"), render: (r) => (r.after_verdict ? VERDICT[r.after_verdict]() : "-") },
    { key: "breach", label: t("Clears a breach"), render: (r) => (r.breach_cleared ? t("Yes") : t("No")) },
  ];
  return (
    <Card title={t("Fixes that lift the score most")} sub={t("Each rule fixed on its own and the score simulated again on this run.")}>
      {q.isLoading ? <Skeleton lines={4} label={t("Loading the top fixes")} />
        : q.isError ? <ErrorState heading={t("The top fixes could not be loaded.")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : !q.data?.rules.length ? <EmptyState heading={t("No failing rules to fix.")} body={t("Every rule of this object passes on this run.")} />
        : <DataTable id="object-top-fixes" columns={cols} rows={q.data.rules} rowKey={(r) => r.check_id} label={t("Fixes that lift the score most")} />}
    </Card>
  );
}
