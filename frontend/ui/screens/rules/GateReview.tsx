"use client";

import "./w5.css";
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { errorSentence } from "@/lib/api/v2/client";
import { answerReview, closeReview, toppedUp, topUpReview, type GateReviewDetail, type GateSample, type Verdict } from "@/lib/api/v2/rule-gate";
import { roleReason, useCan } from "@/lib/permissions";
import { t } from "@/lib/v2/i18n";
import { Badge, Button, Card, DataTable, EmptyState, ErrorState, FieldChip, Skeleton, StatTile, useSheet, useToast } from "@/ui/kit";
import { compactCount, pct } from "./format";
import { gateTone, gateWord, modeSentence } from "./gateText";
import { useGateMode, useGateReview } from "./gateQueries";

const STRATA = (f: string) => (f === "BUKRS" ? t("company codes") : f === "WERKS" ? t("plants") : f === "LAND1" ? t("countries") : f === "BWKEY" ? t("valuation areas") : f === "VKORG" ? t("sales organisations") : f === "EKORG" ? t("purchasing organisations") : f);
const VERDICTS: { v: Verdict; label: () => string }[] = [
  { v: "correct", label: () => t("Right to flag") },
  { v: "wrong", label: () => t("Should not be flagged") },
  { v: "unsure", label: () => t("Cannot tell") },
];

/** The sentence a closed review ends in. */
export function ResultLine({ r }: { r: GateReviewDetail }) {
  const judged = r.correct + r.wrong;
  if (r.status === "passed") return <p role="status"><Badge tone="go">{t("Passed")}</Badge> {t("Passed: at least {low}% precise (estimate {p}%, {n} records judged)", { low: Math.round((r.precision_low ?? 0) * 100), p: Math.round((r.precision ?? 0) * 100), n: judged })}</p>;
  if (r.status === "failed") return <p role="status"><Badge tone="stop">{t("Not passed")}</Badge> {t("Not passed: {wrong} of {judged} should not be flagged", { wrong: r.wrong, judged })}</p>;
  if (r.status === "provisional") return <p role="status"><Badge tone="watch">{t("On trial")}</Badge> {t("On trial: too few failing records to judge. The rule runs but does not count in the score.")}</p>;
  if (r.status === "grandfathered") return <p role="status"><Badge tone="watch">{t("Active before sample reviews")}</Badge> {t("This rule went live before sample reviews. Review a sample to replace this status.")}</p>;
  return null;
}

function Body({ id }: { id: string }) {
  const q = useGateReview(id);
  const mode = useGateMode();
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const sheet = useSheet();
  const [busy, setBusy] = useState<string | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["rules", "gate"] });
  const fail = (e: unknown, f: string) => toast(errorSentence(e, f), "bad");
  const answer = useMutation({ mutationFn: (a: { sample_id: string; verdict: Verdict }) => { setBusy(a.sample_id); return answerReview(id, [a]); }, onSuccess: () => refresh(), onError: (e) => fail(e, t("The answer was not saved.")), onSettled: () => setBusy(null) });
  const close = useMutation({ mutationFn: () => closeReview(id), onSuccess: () => refresh(), onError: (e) => fail(e, t("The review could not be closed.")) });
  const top = useMutation({ mutationFn: () => topUpReview(id), onSuccess: () => refresh(), onError: (e) => fail(e, t("The review could not be extended.")) });
  const allowed = can("approve") || can("review_ai_rules");
  const r = q.data;
  if (q.isLoading || r?.status === "sampling") return <Skeleton lines={6} label={t("Drawing the sample")} />;
  if (q.isError || !r || r.status === "error") return <ErrorState heading={t("The sample could not be drawn")} body={r?.reason ?? undefined} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const closed = r.status !== "open";
  if (!r.samples.length) return (
    <div className="mx-col">
      <EmptyState heading={t("No record fails this rule")} body={t("It can go live on trial. It will not count in the score until it has flagged enough records to judge.")} />
      {closed ? <ResultLine r={r} /> : null}
    </div>
  );
  const answered = r.samples.filter((s) => s.verdict).length;
  const c = r.samples.filter((s) => s.verdict === "correct").length, w = r.samples.filter((s) => s.verdict === "wrong").length;
  const running = c + w ? c / (c + w) : null;
  const why = !allowed ? roleReason("approve") : r.open ? t("{n} records still need an answer.", { n: r.open }) : undefined;
  const topN = r.thresholds?.sample ?? 30;
  return (
    <div className="mx-col">
      <h2 className="mx-card-t">{r.rule_message ?? r.source_ref}</h2>
      <p>{t("This rule would flag {hits} of {population} records. Judge {n} of them.", { hits: compactCount(r.hits ?? 0), population: compactCount(r.population ?? 0), n: r.samples.length })}</p>
      {r.strata ? <p className="mx-muted">{t("The sample covers {a} of {b} {what}", { a: r.strata.groups_in_sample, b: r.strata.groups_total, what: STRATA(r.strata.field) })}</p> : null}
      {r.census ? <p className="mx-muted">{t("Every record the rule flags is in this sample.")}</p> : null}
      <p className="mx-muted">{modeSentence(mode.data?.mode)}</p>
      <dl className="mx-tiles">
        <StatTile label={t("Judged")} value={`${answered} / ${r.samples.length}`} note={t("Records with an answer")} />
        <StatTile label={t("Precision so far")} value={running === null ? t("n/a") : pct(running)} note={t("Records right to flag, of those judged")} />
        <StatTile label={t("Status")} value={<Badge tone={gateTone(r.status)}>{gateWord(r)}</Badge>} note={t("Sample review")} />
      </dl>
      <DataTable<GateSample> label={t("Records to judge")} rows={r.samples} rowKey={(s) => s.id} columns={[
        { key: "k", label: t("Record"), render: (s) => <span className="w5-mono">{s.record_key ?? t("n/a")}</span> },
        { key: "f", label: t("Fields"), render: (s) => <span className="w5-fields">{Object.entries(s.field_values).map(([k, v]) => <span key={k}><FieldChip code={k} /> {v === null || v === "" ? t("empty") : v}</span>)}</span> },
        { key: "v", label: t("Verdict"), render: (s) => (
          <span className="w5-verdicts" role="group" aria-label={t("Verdict for {key}", { key: s.record_key ?? "" })}>
            {VERDICTS.map(({ v, label }) => (
              <Button key={v} variant={s.verdict === v ? "primary" : "secondary"} aria-pressed={s.verdict === v} disabled={!allowed || closed || busy === s.id} title={!allowed ? roleReason("approve") : closed ? t("This review is closed.") : undefined} onClick={() => answer.mutate({ sample_id: s.id, verdict: v })}>{label()}</Button>
            ))}
          </span>
        ) },
        { key: "o", label: t("Record"), render: (s) => s.record_key ? <Button variant="ghost" onClick={() => sheet.open("record", { module: r.module, recordKey: s.record_key })}>{t("Open record")}</Button> : "" },
      ]} />
      {closed ? <ResultLine r={r} /> : (
        <Card title={t("Finish the review")} sub={t("{a} of {n}", { a: answered, n: r.samples.length })}>
          <Button variant="primary" disabled={!!why || close.isPending} title={why ?? (close.isPending ? t("Working…") : undefined)} onClick={() => close.mutate()}>{t("Finish review")}</Button>
          {why ? <p className="mx-muted">{why}</p> : null}
        </Card>
      )}
      {r.status === "failed" && !toppedUp(r) ? <Button variant="secondary" disabled={!allowed || top.isPending} title={!allowed ? roleReason("approve") : undefined} onClick={() => top.mutate()}>{t("Review {n} more", { n: topN })}</Button> : null}
    </div>
  );
}

/** The sample review sheet: judge a sample of the records a rule would flag, then finish. */
export function GateReviewSheet({ arg }: { arg: { id: string } }) {
  return <Body key={arg.id} id={arg.id} />;
}
