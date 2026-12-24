"use client";

import { useEffect, useRef } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { errorSentence } from "@/lib/api/v2/client";
import { useFixture } from "@/lib/api/v2/fixture";
import { getReportRebuilds, rebuildReportFile, rebuildRefusal, type RebuildOut } from "@/lib/api/v2/reports";
import { t } from "@/lib/v2/i18n";
import { Badge, Button, Card, DataTable, ErrorState, Skeleton, StatTile, useSheet } from "@/ui/kit";
import { when } from "./ops/shared";

export interface RebuildArg { id: string; name: string; versionId: string | null; runLabel: string | null }

/** Why the stored file cannot be rebuilt (409 not_rebuildable), in words. */
export function refusalWords(reason: string): string {
  switch (reason) {
    case "no_run": return t("This file was not made from a run, so there is nothing to build it again from.");
    case "stored_before_wave_6": return t("This file was stored before rebuilding was possible.");
    case "kind": return t("This kind of report cannot be rebuilt.");
    case "bundle": return t("This file bundles several reports. Rebuild each report on its own.");
    case "source": return t("This file is a signed certificate. Check its signature instead.");
    default: return t("This file cannot be rebuilt.");
  }
}

/** Why the replay chosen cannot be used (409 replay_not_usable), in words. */
function replayWords(reason: string): string {
  if (reason === "not_a_replay_of_this_run") return t("That replay is of another run, so it cannot be used for the check.");
  if (reason === "not_a_finished_replay_with_the_rules_as_run") return t("Only a finished replay with the rules as they were in the run can be used for the check.");
  return t("The replay of this run cannot be used for the check.");
}

/** Why the full guarantee does not hold, in words. */
export function guaranteeWords(reason: string): string {
  switch (reason) {
    case "renderer_changed": return t("The report layout has changed since this file was made.");
    case "no_replay": return t("This run has not been replayed, so its findings are not proven.");
    case "replay_differs": return t("The replay of this run gave different findings than the original run.");
    case "replay_not_exact": return t("The replay of this run is not exact.");
    case "findings_differ": return t("The findings stored for this run are not those the replay gives.");
    case "inputs_changed": return t("The data behind this report has changed.");
    case "file_differs": return t("The rebuilt file differs from the stored file.");
    default: return reason;
  }
}

/** The one sentence a rebuild ends in. */
export function RebuildSentence({ r, run }: { r: RebuildOut; run: string }) {
  if (r.status === "match") return <p role="status"><Badge tone="go">{t("Identical")}</Badge> {t("This file was rebuilt from run {run} and is identical, byte for byte.", { run })}</p>;
  if (r.status === "inputs_changed") return <p role="status"><Badge tone="watch">{t("Data changed")}</Badge> {t("The data behind this report has changed since it was made: {keys}. The file was not expected to match.", { keys: r.inputs_changed.join(", ") })}</p>;
  if (r.status === "mismatch") return <p role="alert"><Badge tone="stop">{t("Differs")}</Badge> {t("The rebuilt file differs although its inputs are the same. Tell your administrator.")}</p>;
  return <p role="alert"><Badge tone="stop">{t("Failed")}</Badge> {r.error ?? t("The rebuild did not finish.")}</p>;
}

const short = (s: string | null) => (s ? s.slice(0, 12) : "");

function Result({ r, arg }: { r: RebuildOut; arg: RebuildArg }) {
  const sheet = useSheet();
  const run = arg.runLabel ?? arg.versionId ?? "";
  return (
    <div className="mx-col">
      <RebuildSentence r={r} run={run} />
      <dl className="mx-tiles">
        <StatTile label={t("Stored file digest")} value={<code className="mx-code" title={r.original_sha256 ?? ""}>{short(r.original_sha256)}</code>} />
        <StatTile label={t("Rebuilt file digest")} value={<code className="mx-code" title={r.sha256 ?? ""}>{short(r.sha256)}</code>} />
      </dl>
      {r.guarantee.reasons.length ? (
        <>
          <p className="mx-cap">{t("What stops the full guarantee")}</p>
          <ul>{r.guarantee.reasons.map((x) => <li key={x}>{guaranteeWords(x)}</li>)}</ul>
        </>
      ) : <p className="mx-muted">{t("Every link of the chain holds: the run, its findings, the data behind the report and the file.")}</p>}
      {r.guarantee.reasons.includes("no_replay") && arg.versionId
        ? <Button variant="secondary" onClick={() => sheet.open("run-replay", { run: arg.versionId })}>{t("Replay this run")}</Button> : null}
    </div>
  );
}

/** Rebuilds one stored report from its run and checks it against the stored digest, then lists the earlier checks. */
export function RebuildSheet({ arg }: { arg: RebuildArg }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const key = ["v2", "report-rebuilds", arg.id, fx];
  const list = useQuery({ queryKey: key, queryFn: () => getReportRebuilds(arg.id) });
  const go = useMutation({ mutationFn: () => rebuildReportFile(arg.id), onSuccess: () => qc.invalidateQueries({ queryKey: key }) });
  const started = useRef(false);
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    go.mutate();
    // The check runs once when the sheet opens; "Check again" runs it again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const refusal = go.isError ? rebuildRefusal(go.error) : null;
  const earlier = (list.data?.items ?? []).filter((x) => x.id !== go.data?.id);
  return (
    <div className="mx-col">
      <h2 className="mx-card-t">{arg.name}</h2>
      {go.isPending || go.isIdle ? <Skeleton lines={4} label={t("Rebuilding the file")} />
        : refusal ? <ErrorState heading={refusal.detail === "not_rebuildable" ? t("This file cannot be rebuilt") : t("The replay cannot be used")} body={refusal.detail === "not_rebuildable" ? refusalWords(refusal.reason) : replayWords(refusal.reason)} />
        : go.isError ? <ErrorState heading={t("The file could not be rebuilt")} body={errorSentence(go.error, t("The rebuild did not finish."))} retryLabel={t("Try again")} onRetry={() => go.mutate()} />
        : go.data ? <Result r={go.data} arg={arg} /> : null}
      {go.isSuccess ? <Button variant="secondary" onClick={() => go.mutate()}>{t("Check again")}</Button> : null}
      <Card title={t("Earlier checks")}>
        {list.isPending ? <Skeleton lines={2} label={t("Loading earlier checks")} />
          : list.isError ? <ErrorState heading={t("The earlier checks could not be loaded")} retryLabel={t("Try again")} onRetry={() => void list.refetch()} />
          : earlier.length === 0 ? <p className="mx-muted">{t("This file has not been checked before.")}</p>
          : <DataTable<RebuildOut> label={t("Earlier checks")} rows={earlier} rowKey={(x) => x.id} height={240}
              columns={[
                { key: "at", label: t("Checked"), render: (x) => when(x.created_at) },
                { key: "by", label: t("By"), render: (x) => x.requested_by_label ?? "" },
                { key: "st", label: t("Result"), render: (x) => (x.status === "match" ? <Badge tone="go">{t("Identical")}</Badge> : x.status === "inputs_changed" ? <Badge tone="watch">{t("Data changed")}</Badge> : <Badge tone="stop">{x.status === "mismatch" ? t("Differs") : t("Failed")}</Badge>) },
                { key: "ex", label: t("Byte for byte guarantee"), render: (x) => (x.guarantee.byte_exact ? t("Yes") : t("No")) },
              ]} />}
      </Card>
    </div>
  );
}
