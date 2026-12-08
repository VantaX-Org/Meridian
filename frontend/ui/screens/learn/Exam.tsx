"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { academyError, courseUrl, isResult, saveAnswers, startExam, submitAttempt, type Answers, type AttemptPayload } from "@/lib/api/v2/academy";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { formatDate } from "@/lib/format";
import { refreshAcademy, useAttempt } from "@/lib/v2/academy-queries";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Button, Confirm, EmptyState, ErrorState, PageHeader, Skeleton, useToast } from "@/ui/kit";
import { ExamTimer } from "./parts/ExamTimer";
import { isAnswered, QuestionCard } from "./parts/QuestionCard";
import { useLearnCrumbs } from "./util";
import "./learn.css";

const pendingKey = (id: string) => `m-academy-pending-${id}`;
export const optsKey = (id: string) => `m-academy-opts-${id}`;

/** The final assessment: one question at a time, a server-enforced timer, autosave that survives going offline. */
export function Exam({ code }: { code: string }) {
  useInterfaceLang();
  const fx = useFixture();
  const href = (p: string) => withFixture(p, fx);
  const router = useRouter();
  const qc = useQueryClient();
  const toast = useToast();
  const crumbs = useLearnCrumbs();
  const base = `/learn/${courseUrl(code)}`;
  const param = useSearchParams().get("attempt") ?? "";
  const [id, setId] = useState(param);
  const [cool, setCool] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const began = useRef(false);

  // No attempt in the address: start one, once.
  useEffect(() => {
    if (param || began.current) return;
    began.current = true;
    startExam(code).then((p) => { qc.setQueryData(["v2", "academy", fx, "attempt", p.attempt_id], p); setId(p.attempt_id); router.replace(href(`${base}/exam?attempt=${p.attempt_id}`)); })
      .catch((e) => {
        const err = academyError(e);
        if (err?.code === "modules_incomplete") router.replace(href(base));
        else if (err?.code === "cooldown") setCool(err.retry_at ?? "");
        else setFailed(true);
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [param]);

  const q = useAttempt(id);
  const finished = !!q.data && isResult(q.data);
  useEffect(() => { if (finished) router.replace(href(`${base}/result/${id}`)); }, [finished]); // eslint-disable-line react-hooks/exhaustive-deps
  const header = <PageHeader crumbs={crumbs({ label: code.toUpperCase(), href: href(base) }, { label: t("Final assessment") })} title={t("Final assessment")} lead={code.toUpperCase()} back={{ label: t("Course"), href: href(base) }} />;
  if (cool !== null) return <div className="mx-col">{header}<EmptyState heading={cool ? t("You can retake this at {time}", { time: formatDate(cool, "datetime") }) : t("You cannot retake this yet")} action={<Button variant="secondary" href={href(base)} title={t("Back to the course")}>{t("Back to the course")}</Button>} /></div>;
  if (failed || q.isError) return <div className="mx-col">{header}<ErrorState heading={t("The assessment could not load")} retryLabel={t("Try again")} onRetry={() => { began.current = false; setFailed(false); void q.refetch(); }} /></div>;
  if (!id || q.isLoading || !q.data) return <div className="mx-col">{header}<Skeleton lines={6} label={t("Loading the assessment")} /></div>;
  if (isResult(q.data)) return <div className="mx-col">{header}<Skeleton lines={2} label={t("Opening your result")} /></div>;
  return <Run key={id} attempt={q.data} base={base} header={header} onSubmitted={() => void refreshAcademy(qc)} toast={toast} />;
}

function Run({ attempt, base, header, onSubmitted, toast }: { attempt: AttemptPayload; base: string; header: React.ReactNode; onSubmitted: () => void; toast: ReturnType<typeof useToast> }) {
  const fx = useFixture();
  const router = useRouter();
  const qc = useQueryClient();
  const id = attempt.attempt_id;
  const qs = attempt.questions;
  const [answers, setAnswers] = useState<Answers>(attempt.answers ?? {});
  const [at, setAt] = useState(0);
  const [flags, setFlags] = useState<Set<string>>(new Set());
  const [offline, setOffline] = useState(false);
  const [ask, setAsk] = useState(false);
  const [busy, setBusy] = useState(false);
  const latest = useRef(answers);
  const dirty = useRef(false);
  const timer = useRef<number | undefined>(undefined);
  const sent = useRef(false);

  // Keep the options so the result page can show answers as words.
  useEffect(() => { try { sessionStorage.setItem(optsKey(id), JSON.stringify(Object.fromEntries(qs.map((x) => [x.key, x.options])))); } catch { /* storage full or blocked */ } }, [id, qs]);

  const flush = useCallback(async () => {
    if (!dirty.current) return;
    try { await saveAnswers(id, latest.current); dirty.current = false; setOffline(false); try { sessionStorage.removeItem(pendingKey(id)); } catch { /* ignore */ } }
    catch { setOffline(true); try { sessionStorage.setItem(pendingKey(id), JSON.stringify(latest.current)); } catch { /* ignore */ } }
  }, [id]);

  const change = (key: string, v: string | string[]) => {
    const next = { ...latest.current, [key]: v };
    latest.current = next; dirty.current = true; setAnswers(next);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => void flush(), 800);
  };
  useEffect(() => {
    const again = () => void flush();
    const iv = window.setInterval(() => { if (offline) again(); }, 5000);
    window.addEventListener("online", again);
    return () => { window.clearInterval(iv); window.removeEventListener("online", again); window.clearTimeout(timer.current); };
  }, [flush, offline]);
  useEffect(() => {
    const guard = (e: BeforeUnloadEvent) => { if (!sent.current) { e.preventDefault(); e.returnValue = ""; } };
    window.addEventListener("beforeunload", guard);
    return () => window.removeEventListener("beforeunload", guard);
  }, []);

  const submit = useCallback(async () => {
    if (sent.current) return;
    sent.current = true; setBusy(true); window.clearTimeout(timer.current);
    try {
      const r = await submitAttempt(id, latest.current);
      qc.setQueryData(["v2", "academy", fx, "attempt", id], r);
      onSubmitted();
      router.push(withFixture(`${base}/result/${id}`, fx));
    } catch { sent.current = false; setBusy(false); setAsk(false); setOffline(true); toast(t("Could not send your answers. Check your connection and try again."), "bad"); }
  }, [id, qc, fx, router, base, onSubmitted, toast]);

  const left = qs.filter((x) => !isAnswered(x, answers[x.key])).length;
  const x = qs[at];
  return (
    <div className="mx-col">
      {header}
      {offline ? <div className="mx-banner" data-tone="warn" role="status"><p><strong>{t("You are offline.")}</strong> {t("Your answers are kept on this device and will save when you reconnect.")}</p></div> : null}
      <div className="lr-exam-top">
        <ExamTimer expiresAt={attempt.expires_at} onExpire={() => void submit()} />
        <span className="mx-muted">{t("{n} of {total} answered", { n: qs.length - left, total: qs.length })}</span>
      </div>
      <nav className="lr-chips" aria-label={t("Questions")}>
        {qs.map((y, i) => (
          <Button key={y.key} variant={i === at ? "primary" : "secondary"} aria-current={i === at ? "true" : undefined}
            title={t("Go to question {n}", { n: i + 1 })} onClick={() => setAt(i)}>
            {i + 1}{isAnswered(y, answers[y.key]) ? "" : "*"}{flags.has(y.key) ? "!" : ""}
          </Button>
        ))}
      </nav>
      {x ? <QuestionCard question={x} number={at + 1} total={qs.length} value={answers[x.key]} onChange={(v) => change(x.key, v)} flagged={flags.has(x.key)}
        onFlag={() => setFlags((s) => { const n = new Set(s); if (n.has(x.key)) n.delete(x.key); else n.add(x.key); return n; })} disabled={busy} /> : null}
      <span className="lr-row">
        <Button variant="secondary" disabled={at === 0} title={t("Previous question")} onClick={() => setAt(at - 1)}>{t("Previous")}</Button>
        {at < qs.length - 1 ? <Button variant="secondary" title={t("Next question")} onClick={() => setAt(at + 1)}>{t("Next")}</Button> : null}
        <Button variant="primary" disabled={busy} title={t("Finish and send your answers")} onClick={() => (left ? setAsk(true) : void submit())}>{t("Submit assessment")}</Button>
      </span>
      <Confirm open={ask} title={t("Submit with unanswered questions?")} confirmLabel={t("Submit anyway")} cancelLabel={t("Keep going")} onCancel={() => setAsk(false)} onConfirm={() => void submit()}>
        <p>{t("{n} questions have no answer. They count as wrong.", { n: left })}</p>
      </Confirm>
    </div>
  );
}
