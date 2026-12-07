"use client";

import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { useRunsPage } from "@/lib/api/next/runs";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Button, EmptyState, ErrorState, PageHeader, Skeleton } from "@/ui/kit";
import { RunCompare } from "./RunCompare";
import { runPath } from "./util";

/** /runs/compare: the two runs come from ?a= and ?b=; without them the newest two runs are compared (older first). */
export function CompareRoute({ a, b, runs, objects }: { a: string | null; b: string | null; runs?: readonly string[]; objects?: readonly string[] }) {
  useInterfaceLang();
  const fx = useFixture();
  const need = !(a && b);
  const page = useRunsPage({ limit: 2 }, need);
  if (!need) return <RunCompare a={a as string} b={b as string} runs={runs} objects={objects} />;
  if (page.isLoading) return <Skeleton lines={6} label={t("Loading the runs")} />;
  if (page.isError) return <ErrorState heading={t("The runs could not be loaded")} retryLabel={t("Try again")} onRetry={() => page.refetch()} />;
  const v = page.data?.versions ?? [];
  if (v.length < 2) {
    return (
      <>
        <PageHeader title={t("Compare runs")} lead={t("A comparison needs two runs. Start a second run first.")} />
        <EmptyState heading={t("Fewer than two runs")} body={t("Run an object twice, then compare the two runs here.")} action={<Button variant="primary" href={withFixture("/runs", fx)} title={t("Open every run")}>{t("Open runs")}</Button>} />
      </>
    );
  }
  void runPath;
  return <RunCompare a={v[1].id} b={v[0].id} runs={runs} objects={objects} />;
}
