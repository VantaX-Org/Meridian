"use client";

import { useState } from "react";
import { courseUrl, type ReviewItem } from "@/lib/api/v2/academy";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { formatDate } from "@/lib/format";
import { clock } from "@/lib/v2/academy-status";
import { useAttempt, useMyAcademy } from "@/lib/v2/academy-queries";
import { isResult } from "@/lib/api/v2/academy";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Badge, BarList, Button, Card, EmptyState, ErrorState, PageHeader, ScoreRing, Skeleton } from "@/ui/kit";
import { optsKey } from "./Exam";
import { CertificateFace } from "./parts/CertificateFace";
import { courseOf, useCertActions, useLearnCrumbs } from "./util";
import "./learn.css";

type Opts = Record<string, { id: string; text: string }[]>;
const readOpts = (id: string): Opts => { try { return JSON.parse(sessionStorage.getItem(optsKey(id)) ?? "{}") as Opts; } catch { return {}; } };
const words = (opts: Opts, key: string, v: string | string[] | null | undefined): string | null => {
  const list = opts[key];
  if (v === null || v === undefined || !list) return null;
  const one = (i: string) => list.find((o) => o.id === i)?.text ?? null;
  const ids = Array.isArray(v) ? v : [v];
  const out = ids.map(one);
  return out.some((o) => o === null) ? null : out.join(", ");
};

export function ExamResult({ code, attemptId }: { code: string; attemptId: string }) {
  useInterfaceLang();
  const fx = useFixture();
  const href = (p: string) => withFixture(p, fx);
  const crumbs = useLearnCrumbs();
  const act = useCertActions();
  const q = useAttempt(attemptId);
  const me = useMyAcademy();
  const [nowMs] = useState(Date.now);
  const base = `/learn/${courseUrl(code)}`;
  const header = <PageHeader crumbs={crumbs({ label: code.toUpperCase(), href: href(base) }, { label: t("Result") })} title={t("Result")} lead={code.toUpperCase()} back={{ label: t("Course"), href: href(base) }} />;
  if (q.isLoading) return <div className="mx-col">{header}<Skeleton lines={6} label={t("Loading your result")} /></div>;
  if (q.isError || !q.data) return <div className="mx-col">{header}<ErrorState heading={t("The result could not load")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /></div>;
  const r = q.data;
  if (!isResult(r)) return <div className="mx-col">{header}<EmptyState heading={t("This assessment is still open")} action={<Button variant="primary" href={href(`${base}/exam?attempt=${attemptId}`)} title={t("Go back to the open assessment")}>{t("Resume")}</Button>} /></div>;
  const opts = readOpts(attemptId);
  const cert = r.certificate ? me.data?.certificates.find((c) => c.id === r.certificate?.id) : undefined;
  const cooling = !!r.retry_at && new Date(r.retry_at).getTime() > nowMs;
  const weakest = r.module_scores.filter((m) => m.correct < m.total);
  const item = (x: ReviewItem) => {
    const mine = words(opts, x.key, x.your_answer), right = words(opts, x.key, x.correct_answer);
    return (
      <li key={x.key} data-ok={x.correct}>
        <p><Badge tone={x.correct ? "go" : "stop"}>{x.correct ? t("Right") : t("Wrong")}</Badge> {x.prompt}</p>
        {mine ? <p className="mx-muted">{t("Your answer: {a}", { a: mine })}</p> : null}
        {!x.correct && right ? <p>{t("Right answer: {a}", { a: right })}</p> : null}
        {x.explanation ? <p className="mx-muted">{x.explanation}</p> : null}
      </li>
    );
  };
  return (
    <div className="mx-col">
      {header}
      <div className="lr-result">
        <ScoreRing value={r.score_pct} label={t("Score")} naLabel={t("No score")} size={120} />
        <div className="lr-stack">
          <p role="status"><Badge tone={r.passed ? "go" : "stop"}>{r.passed ? t("Passed") : t("Not passed")}</Badge></p>
          {r.status === "expired" ? <p className="mx-muted">{t("Time ran out before you sent your answers. What you had saved was marked.")}</p> : null}
          <dl className="lr-facts">
            <div><dt>{t("Right")}</dt><dd className="mx-num">{t("{c} of {n}", { c: r.correct, n: r.total })}</dd></div>
            <div><dt>{t("Pass mark")}</dt><dd className="mx-num">{r.pass_mark}%</dd></div>
            <div><dt>{t("Time taken")}</dt><dd className="mx-num">{clock(r.duration_s)}</dd></div>
          </dl>
        </div>
      </div>
      {cert ? <CertificateFace cert={cert} onDownload={() => void act.download(cert)} onCopy={() => void act.copy(cert)} /> : null}
      {r.path_certificate ? <Card title={t("Learning path complete")}><p>{t("You have passed every required course. Your path certificate is ready.")}</p><Button variant="primary" href={href(`/learn/certificates/${r.path_certificate.id}`)} title={t("Open your path certificate")}>{t("View path certificate")}</Button></Card> : null}
      {r.module_scores.length ? <Card title={t("By module")}><BarList label={t("Score by module")} max={100} items={r.module_scores.map((m) => ({ id: m.module_key, label: m.title, value: m.total ? Math.round((m.correct / m.total) * 100) : 0, display: t("{c} of {n}", { c: m.correct, n: m.total }), sev: m.correct === m.total ? "good" : "high" }))} /></Card> : null}
      {!r.passed ? (
        <Card title={t("What to do next")}>
          <div className="lr-card">
            {weakest.length ? <ul className="lr-list">{weakest.map((m) => <li key={m.module_key}><span>{m.title}</span><Button variant="secondary" href={href(`/learn/${courseUrl(courseOf(m.module_key))}/${m.module_key}`)} title={t("Go back over this module")}>{t("Review module")}</Button></li>)}</ul> : null}
            <p className="mx-muted">{cooling ? t("You can retake this at {time}", { time: formatDate(r.retry_at as string, "datetime") }) : t("You can retake the assessment now.")}</p>
            <span className="lr-row"><Button variant="primary" disabled={cooling} href={cooling ? undefined : href(base)} title={cooling ? t("Wait until the retake time") : t("Go to the course to start again")}>{t("Retake")}</Button></span>
          </div>
        </Card>
      ) : null}
      {r.review.length ? <Card title={t("Your answers")}><ol className="lr-review">{r.review.map(item)}</ol></Card> : null}
    </div>
  );
}
