"use client";

import { useQueries } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { simulateFix } from "@/lib/api/v2/step9";
import { formatModuleName } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { whole } from "@/lib/v2/format";
import { Skeleton } from "@/ui/kit";
import { score as fmt } from "@/ui/screens/object/format";

const signed = (n: number) => (n > 0 ? `+${fmt(n)}` : fmt(n));

/**
 * What approving a batch does to the score, per object, from POST /simulate/fix with the batch selected.
 * The server rescoring the stored findings is the only source; nothing is guessed in the browser.
 */
export function ApproveImpact({ batchId, modules, records }: { batchId: string; modules: readonly string[]; records?: number }) {
  const fx = useFixture();
  const qs = useQueries({
    queries: modules.map((module) => ({
      queryKey: ["v2", "batch", "impact", fx, batchId, module],
      queryFn: () => simulateFix({ module, batches: [batchId] }),
      retry: false,
      staleTime: 30_000,
    })),
  });
  if (!modules.length) return null;
  if (qs.some((q) => q.isLoading)) return <Skeleton lines={1} label={t("Working out the score change")} />;
  return (
    <ul className="mx-list" aria-label={t("Score change on approval")}>
      {qs.map((q, i) => {
        const r = q.data;
        const name = modules.length > 1 ? `${formatModuleName(modules[i])}: ` : "";
        if (!r || r.before.score == null || r.after.score == null) return <li key={modules[i]} className="mx-muted">{name}{t("The score change could not be worked out for this batch.")}</li>;
        const n = modules.length === 1 && records != null ? records : Object.values(r.method.records_resolved ?? {}).reduce((s, x) => s + x, 0);
        const m = Object.keys(r.method.records_resolved ?? {}).length + (r.method.rules_fixed?.length ?? 0);
        return (
          <li key={modules[i]}>
            {name}
            {t("Approving this batch: DQS {from} to {to} ({delta}), {n} records, {m} rules", {
              from: fmt(r.before.score), to: fmt(r.after.score), delta: signed(r.delta.score ?? r.after.score - r.before.score), n: whole(n), m: whole(m),
            })}
          </li>
        );
      })}
    </ul>
  );
}
