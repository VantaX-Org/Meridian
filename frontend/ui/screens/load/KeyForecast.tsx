"use client";

/** One key forecast: five tabs, run, check, agree and download. Read only against stored data; the mapping is a file, nothing is sent to SAP. */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { agreeScenario, downloadMapping, getScenario, runForecast, validateScenario, type Validation } from "@/lib/api/v2/key-forecast";
import { errorSentence } from "@/lib/api/v2/client";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { formatDate } from "@/lib/format";
import { roleReason, useCan } from "@/lib/permissions";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { ActionMenu, Badge, Button, ErrorState, Hairline, PageHeader, Skeleton, TabPanel, Tabs, useToast } from "@/ui/kit";
import { useCrumbs } from "@/ui/screens/flow";
import { useBack } from "./common";
import { CollisionsTab, MappingTab, RangesTab, SegmentsTab, SummaryTab } from "./KeyForecastTabs";
import { kindName, objectName, violationWords } from "./keyText";

const statusWords = (s: string) => (s === "agreed" ? t("Agreed") : s === "forecast" ? t("Forecast") : s === "archived" ? t("Archived") : t("Draft"));

export function KeyForecast({ id }: { id: string }) {
  useInterfaceLang();
  const fx = useFixture();
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const crumbs = useCrumbs();
  const back = useBack("/load/keys", t("Back to key forecasts"));
  const [tab, setTab] = useState("summary");
  const [validation, setValidation] = useState<Validation | null>(null);
  const q = useQuery({
    queryKey: ["v2", "key-scenario", id, fx], queryFn: () => getScenario(id), staleTime: 5000,
    refetchInterval: (s) => (s.state.data?.latest_run && ["queued", "running"].includes(s.state.data.latest_run.status) ? 3000 : false),
  });
  const refresh = () => void qc.invalidateQueries({ queryKey: ["v2"] });
  const run = useMutation({ mutationFn: () => runForecast(id), onSuccess: () => { setValidation(null); refresh(); toast(t("The forecast was started."), "info"); }, onError: (e) => toast(errorSentence(e, t("The forecast could not be started. Both sides need stored data.")), "bad") });
  const check = useMutation({ mutationFn: () => validateScenario(id), onSuccess: (v) => { setValidation(v); setTab("mapping"); }, onError: (e) => toast(errorSentence(e, t("The mapping could not be checked.")), "bad") });
  const agree = useMutation({ mutationFn: () => agreeScenario(id), onSuccess: () => { refresh(); toast(t("The mapping is agreed."), "good"); }, onError: (e) => toast(errorSentence(e, t("The mapping could not be agreed.")), "bad") });

  if (q.isPending) return <Skeleton lines={8} label={t("Loading the forecast")} />;
  if (q.isError || !q.data) return <ErrorState heading={t("The forecast could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const s = q.data;
  const last = s.latest_run ?? null;
  const running = last ? last.status === "queued" || last.status === "running" : false;
  const done = last?.status === "done";
  const firstViolation = validation && !validation.ok ? violationWords(validation.violations[0].code, validation.violations[0].count) : null;
  const agreeTip = !can("approve") ? roleReason("approve") : s.status === "agreed" ? t("The mapping is already agreed.") : validation?.ok ? undefined : firstViolation ?? t("Check the mapping first.");
  const tabs = [{ id: "summary", label: t("Summary") }, { id: "collisions", label: t("Collisions") }, { id: "ranges", label: t("Number ranges") }, { id: "mapping", label: t("Mapping") },
    ...(s.objects.length === 1 && s.objects[0] === "business_partner" ? [] : [{ id: "segments", label: t("Segments") }])];
  const at = tabs.some((x) => x.id === tab) ? tab : "summary";
  const runId = done ? last?.id : undefined;
  const onRun = () => run.mutate();
  return (
    <>
      <PageHeader crumbs={crumbs("load", s.name)} back={back} title={s.name}
        context={<>{kindName(s.kind)} <Badge tone={s.status === "agreed" ? "go" : s.status === "forecast" ? "info" : "neutral"}>{statusWords(s.status)}</Badge> {last?.finished_at ? t("Last run {date}", { date: formatDate(last.finished_at, "date") }) : ""}</>}
        actions={<>
          <Button variant="primary" disabled={!can("analyse") || running || run.isPending} title={can("analyse") ? undefined : roleReason("analyse")} onClick={onRun}>{t("Run forecast")}</Button>
          <Button variant="secondary" disabled={!done || check.isPending} title={done ? t("Look for numbers that would clash or not fit") : t("Run the forecast first")} onClick={() => check.mutate()}>{t("Check mapping")}</Button>
          <Button variant="secondary" disabled={!!agreeTip || agree.isPending} title={agreeTip} onClick={() => agree.mutate()}>{t("Agree")}</Button>
          <ActionMenu label={t("Download mapping")} title={can("export") ? t("The agreed mapping as a file, one object at a time") : roleReason("export")}
            items={s.objects.map((o) => ({ id: o, label: objectName(o), disabled: !can("export") || !done, onClick: () => void downloadMapping(id, o, "csv").catch((e) => toast(errorSentence(e, t("The file could not be downloaded.")), "bad")) }))} />
        </>} />
      <Hairline label={t("Forecast in progress")} items={running ? [{ id: id, label: s.name, pct: null, meta: last?.status === "queued" ? t("Queued") : t("Working") }] : []} />
      {last?.status === "failed" ? (
        <ErrorState heading={t("The forecast failed")} body={last.error ?? undefined} retryLabel={t("Run again")} onRetry={onRun} />
      ) : null}
      <Tabs idBase="mx-keys" label={t("Forecast views")} value={at} onChange={setTab} items={tabs} />
      <TabPanel idBase="mx-keys" value={at} className="mx-col">
        {at === "summary" ? <SummaryTab runId={runId} onRun={onRun} /> : null}
        {at === "collisions" ? <CollisionsTab scenario={s} runId={runId} onRun={onRun} /> : null}
        {at === "ranges" ? <RangesTab runId={runId} onRun={onRun} configHref={withFixture("/systems", fx)} /> : null}
        {at === "mapping" ? <MappingTab scenario={s} validation={validation} onRun={onRun} hasRun={!!runId} /> : null}
        {at === "segments" ? <SegmentsTab runId={runId} onRun={onRun} /> : null}
      </TabPanel>
    </>
  );
}
