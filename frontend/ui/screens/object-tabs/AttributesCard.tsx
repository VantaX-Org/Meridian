"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { missingTablesOf409, startAttrRun } from "@/lib/api/v2/attributes";
import { errorSentence } from "@/lib/api/v2/client";
import { roleReason, useCan } from "@/lib/permissions";
import { t } from "@/lib/v2/i18n";
import { Badge, Button, Card, ErrorState, Skeleton, useSheet, useToast } from "@/ui/kit";
import { ExtractSettingsCard } from "./ExtractSettingsCard";
import { is404, useAttrRuns, useAttrStatus } from "./attrQueries";

/** The on-premises model line: where the text goes, or that nothing leaves the built-in parser. */
export function ModelLine({ model }: { model: { configured: boolean; kind: string | null; host: string | null; allowed: boolean; reason: string | null; model: string | null } }) {
  if (model.configured && !model.allowed) return <p role="alert"><Badge tone="stop">{t("Refused")}</Badge> {t("Refused: {host} is not inside your network.", { host: model.host ?? "" })}</p>;
  if (model.configured) return <p>{t("On-premises model: {host} ({model})", { host: model.host ?? "", model: model.model ?? model.kind ?? "" })}</p>;
  return <p className="mx-muted">{t("Aletheia is off: only the built-in parser is used. No text leaves your network.")}</p>;
}

/** Attributes found in text, on the Fixes tab of an object that has text sources. Hidden when the server has no extraction. */
export function AttributesCard({ module, runId }: { module: string; runId: string | null }) {
  const status = useAttrStatus();
  const runs = useAttrRuns(module);
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const sheet = useSheet();
  const [missing, setMissing] = useState<string[]>([]);
  const start = useMutation({
    mutationFn: () => startAttrRun(module, runId),
    onSuccess: () => { setMissing([]); void qc.invalidateQueries({ queryKey: ["attrs"] }); toast(t("Finding attributes started"), "good"); },
    onError: (e) => {
      const tables = missingTablesOf409(e);
      if (tables) setMissing(tables);
      else toast((e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail === "run_already_active" ? t("A run is already in progress.") : errorSentence(e, t("The run could not start.")), "bad");
    },
  });
  if (is404(status.error) || (status.data && !status.data.sources.length)) return null;
  if (status.isLoading || runs.isLoading) return <Skeleton lines={3} label={t("Loading attributes")} />;
  if (status.isError || runs.isError || !status.data) return <ErrorState heading={t("The attributes could not be loaded")} retryLabel={t("Try again")} onRetry={() => { void status.refetch(); void runs.refetch(); }} />;
  const run = runs.data?.items.find((r) => r.status === "done") ?? null;
  const c = run?.counts ?? {};
  const allowed = can("analyse");
  return (
    <Card title={t("Attributes found in text")} sub={t("Values for characteristics and fields, found in descriptions")}
      action={<Button variant="secondary" disabled={!allowed || !status.data.enabled || start.isPending} title={!allowed ? roleReason("analyse") : !status.data.enabled ? t("Reading text is off for this tenant.") : start.isPending ? t("Working…") : undefined} onClick={() => start.mutate()}>{t("Find attributes")}</Button>}>
      <ModelLine model={status.data.model} />
      {missing.length ? <p role="alert">{t("Classification tables are not in this extraction")}. {t("Missing: {tables}. Extract them, then run it again.", { tables: missing.join(", ") })}</p> : null}
      {run ? (
        <>
          <p>{t("{a} ready to accept, {b} to review, {c} disagree with the stored value", { a: c.proposed ?? 0, b: (c.review ?? 0) + (c.ambiguous ?? 0), c: c.conflict ?? 0 })}</p>
          <Button variant="primary" onClick={() => sheet.open("attribute-review", { module, runId: run.id })}>{t("Review")}</Button>
        </>
      ) : <p className="mx-muted">{status.data.enabled ? t("Nothing found in text yet") : t("Reading text is off for this tenant.")}</p>}
    </Card>
  );
}

/** The count of values waiting for a person on the Clean board. Hidden at zero or when the server has no extraction. */
export function AttrCountChip({ module }: { module: string }) {
  const runs = useAttrRuns(module);
  const c = runs.data?.items.find((r) => r.status === "done")?.counts;
  const n = c ? (c.review ?? 0) + (c.ambiguous ?? 0) + (c.conflict ?? 0) : 0;
  return n > 0 ? <Badge tone="watch">{t("Attributes to review: {n}", { n })}</Badge> : null;
}

/** Engine screen: whether the text reader is on, and where its model runs. Hidden when the server has no extraction. */
export function ReadingTextCard() {
  const q = useAttrStatus();
  if (is404(q.error)) return null;
  if (q.isLoading) return <Skeleton lines={2} label={t("Loading attributes")} />;
  if (q.isError || !q.data) return <ErrorState heading={t("The attributes could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  return (
    <>
      <Card title={t("Reading text")} sub={t("Finds values for characteristics in descriptions")}><ModelLine model={q.data.model} />{q.data.enabled ? null : <p className="mx-muted">{t("Reading text is off for this tenant.")}</p>}</Card>
      <ExtractSettingsCard />
    </>
  );
}
