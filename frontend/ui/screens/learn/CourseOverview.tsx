"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { academyError, courseUrl, startExam } from "@/lib/api/v2/academy";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { formatDate } from "@/lib/format";
import { courseBadge, minutesText } from "@/lib/v2/academy-status";
import { useCourse } from "@/lib/v2/academy-queries";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Badge, Button, Card, Confirm, ErrorState, PageHeader, Skeleton, useToast } from "@/ui/kit";
import { ModuleSteps } from "./parts/ModuleSteps";
import { useLearnCrumbs } from "./util";
import "./learn.css";

export function CourseOverview({ code }: { code: string }) {
  useInterfaceLang();
  const fx = useFixture();
  const href = (p: string) => withFixture(p, fx);
  const router = useRouter();
  const qc = useQueryClient();
  const toast = useToast();
  const crumbs = useLearnCrumbs();
  const q = useCourse(code);
  const [ask, setAsk] = useState(false);
  const [busy, setBusy] = useState(false);
  const c = q.data;
  const header = <PageHeader crumbs={crumbs({ label: c?.title ?? code.toUpperCase() })} title={c?.title ?? code.toUpperCase()} lead={c?.summary} back={{ label: t("Learning"), href: href("/learn") }} />;
  if (q.isLoading) return <div className="mx-col">{header}<Skeleton lines={6} label={t("Loading the course")} /></div>;
  if (q.isError || !c) return <div className="mx-col">{header}<ErrorState heading={t("This course could not load")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /></div>;
  const b = courseBadge(c.status);
  const base = `/learn/${courseUrl(c.code)}`;
  const minutes = Math.round(c.modules.reduce((n, m) => n + m.duration_s, 0) / 60);
  const cooling = !!c.exam.retry_at && new Date(c.exam.retry_at).getTime() > Date.now();
  const canStart = c.exam.unlocked && !cooling;
  const why = !c.exam.unlocked ? t("Finish every module to unlock the final assessment") : cooling ? t("You can retake this at {time}", { time: formatDate(c.exam.retry_at as string, "datetime") }) : t("Start the final assessment");
  const start = async () => {
    setBusy(true);
    try {
      const p = await startExam(c.code);
      qc.setQueryData(["v2", "academy", fx, "attempt", p.attempt_id], p);
      router.push(href(`${base}/exam?attempt=${p.attempt_id}`));
    } catch (e) {
      const err = academyError(e);
      toast(err?.code === "cooldown" ? t("You can retake this later.") : err?.code === "modules_incomplete" ? t("Finish every module first.") : t("The assessment could not start."), "bad");
      setAsk(false);
    } finally { setBusy(false); }
  };
  return (
    <div className="mx-col">
      {header}
      <dl className="lr-facts">
        <div><dt>{t("Status")}</dt><dd><Badge tone={b.tone}>{b.word}</Badge></dd></div>
        <div><dt>{t("Modules")}</dt><dd className="mx-num">{c.modules.length}</dd></div>
        <div><dt>{t("Length")}</dt><dd>{minutesText(minutes)}</dd></div>
        <div><dt>{t("Pass mark")}</dt><dd className="mx-num">{c.pass_mark}%</dd></div>
      </dl>
      <Card title={t("Modules")}>
        <ModuleSteps modules={c.modules} label={t("Modules of this course")} href={(m) => href(`${base}/${m.key}`)} />
      </Card>
      <Card title={t("Final assessment")} sub={t("{n} questions, {m} minutes, {p} percent to pass", { n: c.questions_per_attempt, m: c.time_limit_min, p: c.pass_mark })}>
        <div className="lr-card">
          <p className="mx-muted">{why}</p>
          <span className="lr-row"><Button variant="primary" disabled={!canStart} title={why} onClick={() => setAsk(true)}>{t("Start final assessment")}</Button></span>
        </div>
      </Card>
      {c.exam.attempts.length ? (
        <Card title={t("Previous attempts")}>
          <ul className="lr-list">
            {c.exam.attempts.map((a) => (
              <li key={a.id}>
                <span>{t("Attempt {n}", { n: a.attempt_no })}, {formatDate(a.started_at, "datetime")}</span>
                <span className="lr-row">
                  {a.score_pct !== null ? <span className="mx-num">{a.score_pct}%</span> : null}
                  {a.status === "open"
                    ? <Button variant="secondary" href={href(`${base}/exam?attempt=${a.id}`)} title={t("Go back to this open assessment")}>{t("Resume")}</Button>
                    : <Button variant="ghost" href={href(`${base}/result/${a.id}`)} title={t("See the result of this attempt")}>{t("View result")}</Button>}
                </span>
              </li>
            ))}
          </ul>
        </Card>
      ) : null}
      <Confirm open={ask} title={t("Start the final assessment?")} confirmLabel={busy ? t("Starting") : t("Start")} cancelLabel={t("Not now")} onCancel={() => setAsk(false)} onConfirm={() => void start()}>
        <p>{t("You have {m} minutes. The timer cannot be paused. You need {p} percent to pass.", { m: c.time_limit_min, p: c.pass_mark })}</p>
      </Confirm>
    </div>
  );
}
