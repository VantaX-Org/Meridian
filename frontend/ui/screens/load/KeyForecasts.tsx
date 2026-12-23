"use client";

/** The merge scenarios: what would be merged into what, and how many numbers still need a decision. */
import { useQuery } from "@tanstack/react-query";
import { getScenarios, type Scenario } from "@/lib/api/v2/key-forecast";
import { getSystemsExtended } from "@/lib/api/v2/runs";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { formatDate } from "@/lib/format";
import { roleReason, useCan } from "@/lib/permissions";
import { whole } from "@/lib/v2/format";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Badge, Button, Card, DataTable, EmptyState, ErrorState, PageHeader, Skeleton, useSheet } from "@/ui/kit";
import { useCrumbs } from "@/ui/screens/flow";
import { useBack } from "./common";
import { kindName } from "./keyText";

const statusWords = (s: string) => (s === "agreed" ? t("Agreed") : s === "forecast" ? t("Forecast") : s === "archived" ? t("Archived") : t("Draft"));

/** Collisions a person still has to decide, summed over the objects of the latest run. */
export const needsDecision = (s: Scenario): number => Object.values(s.latest_run?.summary ?? {}).reduce((n, o) => n + o.needs_decision, 0);

export function KeyForecasts() {
  useInterfaceLang();
  const fx = useFixture();
  const can = useCan();
  const sheet = useSheet();
  const crumbs = useCrumbs();
  const back = useBack();
  const q = useQuery({ queryKey: ["v2", "key-scenarios", fx], queryFn: getScenarios, staleTime: 10000 });
  const sys = useQuery({ queryKey: ["v2", "systems", fx], queryFn: getSystemsExtended, staleTime: 30000 });
  const name = (id: string) => sys.data?.find((x) => x.id === id)?.name ?? id.slice(0, 8);
  const items = q.data?.items.filter((s) => s.status !== "archived") ?? [];
  return (
    <>
      <PageHeader crumbs={crumbs("load", t("Key forecast"))} back={back} title={t("Key forecast")} context={t("Number collisions before systems, company codes or plants are merged.")}
        actions={<Button variant="primary" disabled={!can("analyse")} title={can("analyse") ? undefined : roleReason("analyse")} onClick={() => sheet.open("key-scenario", null)}>{t("New forecast")}</Button>} />
      <Card title={t("Forecasts")}>
        {q.isPending ? <Skeleton lines={4} label={t("Loading forecasts")} />
          : q.isError || !q.data ? <ErrorState heading={t("The forecasts could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
          : items.length === 0 ? <EmptyState heading={t("No merge has been forecast")} body={t("Name the systems, company codes or plants to merge and see which numbers would collide.")} />
          : (
            <DataTable<Scenario> label={t("Forecasts")} rows={items} rowKey={(s) => s.id} height={360} onSelect={(s) => { window.location.assign(withFixture(`/load/keys/${s.id}`, fx)); }}
              columns={[
                { key: "n", label: t("Name"), sort: (s) => s.name, render: (s) => <a href={withFixture(`/load/keys/${s.id}`, fx)}>{s.name}</a> },
                { key: "k", label: t("Merges"), render: (s) => kindName(s.kind) },
                { key: "f", label: t("Sources to target"), render: (s) => `${s.sources.map((x) => name(x.system_id)).join(", ")} ${t("to")} ${name(s.target.system_id)}` },
                { key: "st", label: t("Status"), render: (s) => <Badge tone={s.status === "agreed" ? "go" : s.status === "forecast" ? "info" : "neutral"}>{statusWords(s.status)}</Badge> },
                { key: "r", label: t("Last run"), sort: (s) => s.latest_run?.finished_at ?? "", render: (s) => (s.latest_run?.finished_at ? formatDate(s.latest_run.finished_at, "date") : t("Never")) },
                { key: "d", label: t("To decide"), align: "end", sort: needsDecision, render: (s) => (s.latest_run ? whole(needsDecision(s)) : "") },
              ]} />
          )}
      </Card>
    </>
  );
}
