"use client";

import "./w5.css";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { errorSentence } from "@/lib/api/v2/client";
import { answerIntent, approveIntent, getIntent, readingText, startIntent, type Expected, type GateReview, type IntentDetail, type RuleTest } from "@/lib/api/v2/rule-gate";
import { roleReason, useCan } from "@/lib/permissions";
import { t } from "@/lib/v2/i18n";
import { Badge, Button, Card, EmptyState, ErrorState, FieldChip, Skeleton, Toggle, useSheet, useToast, YamlView } from "@/ui/kit";

const GROUPS: { id: string; title: () => string; kinds: RuleTest["kind"][] }[] = [
  { id: "flags", title: () => t("Records it flags"), kinds: ["real_fail", "derived_fail"] },
  { id: "passes", title: () => t("Records it passes"), kinds: ["real_pass"] },
  { id: "skips", title: () => t("Records it does not judge"), kinds: ["out_of_scope"] },
];
/** What a "No" answer means for a test the engine judged as `actual`: the other outcomes. */
const OTHER: Record<Expected, Expected[]> = { fail: ["pass"], pass: ["fail"], out_of_scope: ["pass", "fail"] };
const sayExpected = (e: Expected) => (e === "pass" ? t("No, it should pass") : t("No, it should fail"));

function Row({ test, busy, allowed, onAnswer }: { test: RuleTest; busy: boolean; allowed: boolean; onAnswer: (e: Expected) => void }) {
  const actual = test.actual ?? "fail";
  const yes = test.expected === actual, no = !!test.expected && test.expected !== actual;
  const why = !allowed ? roleReason("approve") : undefined;
  return (
    <li className="w5-item" data-state={no ? "wrong" : undefined}>
      <span className="w5-mono">{test.record_key ?? t("n/a")}</span>
      <span className="w5-fields">{Object.entries(test.field_values).map(([k, v]) => <span key={k}><FieldChip code={k} /> {v === null || v === "" ? t("empty") : v}</span>)}</span>
      {test.change_note ? <span className="mx-muted">{test.change_note}</span> : null}
      <span className="w5-verdicts" role="group" aria-label={t("Is that right? {key}", { key: test.record_key ?? "" })}>
        <span>{t("Is that right?")}</span>
        <Button variant={yes ? "primary" : "secondary"} aria-pressed={yes} disabled={!allowed || busy} title={why} onClick={() => onAnswer(actual)}>{t("Yes")}</Button>
        {OTHER[actual].map((e) => <Button key={e} variant={no && test.expected === e ? "primary" : "secondary"} aria-pressed={no && test.expected === e} disabled={!allowed || busy} title={why} onClick={() => onAnswer(e)}>{sayExpected(e)}</Button>)}
      </span>
    </li>
  );
}

/**
 * The meaning check of a rule written in plain language: what you asked for beside what the rule does, and real
 * records it flags, passes and leaves out, each to confirm. Approval starts the sample review.
 */
export function IntentCheck({ draftId, description, onApproved, onEditDescription, onEditRule }: {
  draftId: string; description: string; onApproved?: (review: GateReview) => void; onEditDescription?: () => void; onEditRule?: () => void;
}) {
  const fx = useFixture();
  const can = useCan();
  const toast = useToast();
  const sheet = useSheet();
  const qc = useQueryClient();
  const [id, setId] = useState<string | null>(null);
  const [read, setRead] = useState(false);
  const [busy, setBusy] = useState(false);
  const [approved, setApproved] = useState<GateReview | null>(null);
  const key = ["rules", "intent", fx, id] as const;
  const q = useQuery({ queryKey: key, queryFn: () => getIntent(id as string), enabled: !!id, retry: false, refetchInterval: (s) => (s.state.data?.status === "building" ? 2000 : false) });
  const allowed = can("manage_rules") || can("approve") || can("review_ai_rules");
  const fail = (e: unknown, f: string) => toast(errorSentence(e, f), "bad");
  const start = useMutation({ mutationFn: () => startIntent(draftId, description), onSuccess: (c) => setId(c.id), onError: (e) => fail(e, t("The meaning check could not start.")) });
  const answer = useMutation({ mutationFn: (a: { test_id: string; expected: Expected }) => { setBusy(true); return answerIntent(id as string, [a]); }, onSuccess: () => qc.invalidateQueries({ queryKey: key }), onError: (e) => fail(e, t("The answer was not saved.")), onSettled: () => setBusy(false) });
  const approve = useMutation({ mutationFn: () => approveIntent(id as string, read), onSuccess: (r) => { setApproved(r.review); void qc.invalidateQueries({ queryKey: key }); onApproved?.(r.review); }, onError: (e) => fail(e, t("The rule could not be approved.")) });

  if (!id) return (
    <Card title={t("Check the meaning")} sub={t("See what the rule does in words and on real records before it goes to sample review.")}>
      <Button variant="primary" disabled={!allowed || start.isPending} title={!allowed ? roleReason("manage_rules") : start.isPending ? t("Working…") : undefined} onClick={() => start.mutate()}>{t("Check what the rule does")}</Button>
    </Card>
  );
  if (q.isLoading || q.data?.status === "building") return <Skeleton lines={5} label={t("Finding test records")} />;
  const c: IntentDetail | undefined = q.data;
  if (q.isError || !c || c.status === "error") return <ErrorState heading={t("The test records could not be built")} body={c?.reason ?? undefined} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  if (!c.tests.length) return <EmptyState heading={t("No stored data to test against")} body={t("Extract this object first.")} />;
  const open = c.tests.filter((x) => !x.expected).length;
  const mismatch = c.status === "mismatch" || c.tests.some((x) => x.expected && x.expected !== x.actual);
  const done = c.status === "approved";
  const needRead = !c.paraphrase_complete && !read;
  const why = !allowed ? roleReason("approve") : open ? t("{n} records still need an answer.", { n: open }) : mismatch ? t("The rule does not do what you asked.") : needRead ? t("Confirm that you read the rule text.") : undefined;
  return (
    <div className="mx-col">
      <div className="w5-cols">
        <div><h3 className="mx-card-t">{t("You asked for")}</h3><p>{c.description || description}</p></div>
        <div>
          <h3 className="mx-card-t">{t("The rule does this")}</h3>
          <p>{readingText(c.paraphrase)}</p>
          {!c.paraphrase_complete ? <><p className="mx-muted">{t("Part of this rule has no plain reading; read the rule text")}</p>{c.rule_text ? <YamlView label={t("Rule definition")} text={c.rule_text} /> : null}</> : null}
        </div>
      </div>
      {mismatch ? (
        <div role="alert" className="w5-item" data-state="wrong">
          <strong>{t("The rule does not do what you asked")}</strong>
          <span className="w5-verdicts">
            {onEditDescription ? <Button variant="secondary" onClick={onEditDescription}>{t("Change the description")}</Button> : null}
            {onEditRule ? <Button variant="secondary" onClick={onEditRule}>{t("Edit the rule")}</Button> : null}
          </span>
        </div>
      ) : null}
      {GROUPS.map((g) => {
        const rows = c.tests.filter((x) => g.kinds.includes(x.kind));
        return rows.length ? (
          <section key={g.id} aria-label={g.title()}>
            <h3 className="mx-card-t">{g.title()}</h3>
            <ul className="mx-list">{rows.map((x) => <Row key={x.id} test={x} busy={busy || done} allowed={allowed} onAnswer={(e) => answer.mutate({ test_id: x.id, expected: e })} />)}</ul>
          </section>
        ) : null;
      })}
      {done ? (
        <p role="status"><Badge tone="go">{t("Approved")}</Badge> {t("The meaning is approved. The sample review is next.")}{" "}
          {(approved?.id ?? c.gate_review_id) ? <Button variant="ghost" onClick={() => sheet.open("rule-gate-review", { id: (approved?.id ?? c.gate_review_id) as string })}>{t("Open the sample review")}</Button> : null}</p>
      ) : (
        <Card title={t("Approve the meaning")} sub={t("{a} of {n}", { a: c.tests.length - open, n: c.tests.length })}>
          {!c.paraphrase_complete ? <Toggle label={t("I read the rule text")} checked={read} onChange={setRead} /> : null}
          <Button variant="primary" disabled={!!why || approve.isPending} title={why ?? (approve.isPending ? t("Working…") : undefined)} onClick={() => approve.mutate()}>{t("Approve and send to sample review")}</Button>
          {why ? <p className="mx-muted">{why}</p> : null}
        </Card>
      )}
    </div>
  );
}
