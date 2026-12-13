"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { academyError, checkTask, courseUrl, openTask, postTranscriptRead, postVideo, startCheck, submitAttempt, type Answers, type AttemptPayload, type AttemptResult, type CourseModule } from "@/lib/api/v2/academy";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { refreshAcademy, useCourse } from "@/lib/v2/academy-queries";
import { setActiveTask } from "@/lib/v2/academy-task";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import { Badge, Button, Card, ErrorState, PageHeader, Skeleton, Stepper, TabPanel, Tabs, useToast } from "@/ui/kit";
import { isAnswered, QuestionCard } from "./parts/QuestionCard";
import { ModuleSteps, phaseSteps } from "./parts/ModuleSteps";
import { useLearnCrumbs } from "./util";
import "./learn.css";

const paragraphs = (md: string): string[] => md.split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);

export function ModulePlayer({ code, moduleKey }: { code: string; moduleKey: string }) {
  useInterfaceLang();
  const fx = useFixture();
  const href = (p: string) => withFixture(p, fx);
  const router = useRouter();
  const qc = useQueryClient();
  const toast = useToast();
  const crumbs = useLearnCrumbs();
  const q = useCourse(code);
  const [tab, setTab] = useState("transcript");
  const c = q.data;
  const m = c?.modules.find((x) => x.key === moduleKey);
  const base = `/learn/${courseUrl(code)}`;
  const after = () => { void q.refetch(); void refreshAcademy(qc); };
  const header = <PageHeader crumbs={crumbs({ label: c?.title ?? code.toUpperCase(), href: href(base) }, { label: m?.title ?? moduleKey })} title={m?.title ?? moduleKey} lead={c?.title} back={{ label: c?.title ?? t("Course"), href: href(base) }} />;
  if (q.isLoading) return <div className="mx-col">{header}<Skeleton lines={8} label={t("Loading the module")} /></div>;
  if (q.isError || !c || !m) return <div className="mx-col">{header}<ErrorState heading={t("This module could not load")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /></div>;
  if (m.progress.locked) {
    const prev = c.modules[m.position - 2];
    return <div className="mx-col">{header}<Card title={t("This module is locked")}><p>{t("Finish module {n} first", { n: prev ? prev.position : 1 })}</p><Button variant="primary" href={href(prev ? `${base}/${prev.key}` : base)} title={t("Go to the module you need to finish")}>{t("Go to module {n}", { n: prev ? prev.position : 1 })}</Button></Card></div>;
  }
  const phases = phaseSteps(m);
  const next = c.modules[m.position];
  return (
    <div className="mx-col">
      {header}
      <div className="lr-player">
        <div className="lr-stack">
          <Watch m={m} onDone={after} />
          <Tabs idBase="lr-mod" label={t("About this module")} value={tab} onChange={setTab} items={[{ id: "transcript", label: t("Transcript") }, { id: "objectives", label: t("What you will learn") }]} />
          <TabPanel idBase="lr-mod" value="transcript" className="lr-prose">
            {tab === "transcript" ? <>{paragraphs(m.transcript_md).map((p, i) => <p key={i}>{p}</p>)}</> : null}
          </TabPanel>
          <TabPanel idBase="lr-mod" value="objectives" className="lr-prose">
            {tab === "objectives" ? <ul>{m.objectives.map((o) => <li key={o}>{o}</li>)}</ul> : null}
          </TabPanel>
          {!m.progress.video_done ? (
            <span className="lr-row"><Button variant="secondary" title={t("Mark the transcript as read so this module counts as watched")} onClick={() => void postTranscriptRead(m.key).then(() => { toast(t("Transcript marked as read."), "good"); after(); }).catch(() => toast(t("Could not save that."), "bad"))}>{t("I have read the transcript")}</Button></span>
          ) : null}
          {m.task.kind ? <TaskCard m={m} onDone={after} href={href} /> : null}
          <CheckCard m={m} onDone={after} />
          {m.progress.completed ? (
            <span className="lr-row">
              {next ? <Button variant="primary" href={href(`${base}/${next.key}`)} title={t("Go to the next module")}>{t("Next module")}</Button> : <Button variant="primary" href={href(base)} title={t("Go back to the course to start the final assessment")}>{t("Go to the final assessment")}</Button>}
              <Button variant="ghost" onClick={() => router.push(href(base))} title={t("Back to the course overview")}>{t("Course overview")}</Button>
            </span>
          ) : null}
        </div>
        <aside className="lr-side" aria-label={t("Progress")}>
          <Card title={t("This module")}><Stepper steps={phases.steps} current={phases.current} label={t("Steps in this module")} size="compact" /></Card>
          <Card title={t("All modules")}><ModuleSteps modules={c.modules} label={t("Modules of this course")} href={(x) => href(`${base}/${x.key}`)} /></Card>
        </aside>
      </div>
    </div>
  );
}

/** The video, posting progress every 15 s while it plays and on pause and end. No video: say so and point at the transcript. */
function Watch({ m, onDone }: { m: CourseModule; onDone: () => void }) {
  const ref = useRef<HTMLVideoElement>(null);
  const last = useRef(0);
  const send = (ended: boolean) => {
    const v = ref.current;
    if (!v) return;
    const s = Math.floor(v.currentTime);
    if (!ended && s === last.current) return;
    last.current = s;
    void postVideo(m.key, s, ended).then((r) => { if (r.video_done && !m.progress.video_done) onDone(); }).catch(() => undefined);
  };
  useEffect(() => {
    const id = window.setInterval(() => { if (ref.current && !ref.current.paused) send(false); }, 15_000);
    return () => window.clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [m.key]);
  if (!m.video?.mp4) return <div className="lr-soon"><p>{t("This module has no video yet. Read the transcript to continue.")}</p></div>;
  const seek = (at: number) => { const v = ref.current; if (!v) return; v.currentTime = at; void v.play().catch(() => undefined); };
  const mmss = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  return (
    <>
      <video ref={ref} className="lr-video" controls preload="metadata" poster={m.video.poster ?? undefined} src={m.video.mp4} onPause={() => send(false)} onEnded={() => send(true)}>
        {m.video.captions ? <track kind="captions" src={m.video.captions} srcLang="en" label={t("English")} default /> : null}
      </video>
      {m.chapters.length ? (
        <nav className="lr-row" aria-label={t("Chapters")}>
          {m.chapters.map((c) => <Button key={c.t} variant="ghost" title={t("Jump to this part of the video")} onClick={() => seek(c.t)}>{`${mmss(c.t)} ${c.label}`}</Button>)}
        </nav>
      ) : null}
    </>
  );
}

function TaskCard({ m, onDone, href }: { m: CourseModule; onDone: () => void; href: (p: string) => string }) {
  const router = useRouter();
  const toast = useToast();
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const task = m.task;
  const done = m.progress.task_done;
  const course = m.key.split("-").slice(0, 2).join("-");
  const check = async (evidence: { attested?: boolean }) => {
    setBusy(true);
    try {
      const r = await checkTask(m.key, evidence);
      if (r.done) { setActiveTask(null); toast(t("Task done."), "good"); onDone(); } else toast(r.reason ?? t("Not done yet. Try the task, then check again."), "bad");
    } catch { toast(t("Could not check that."), "bad"); } finally { setBusy(false); }
  };
  const open = async () => {
    try {
      const o = await openTask(m.key);
      setActiveTask({ moduleKey: m.key, course, title: m.title, kind: o.kind ?? "route", instruction: o.instruction ?? "" });
      if (o.target) router.push(href(o.target));
    } catch { toast(t("Could not open the task."), "bad"); }
  };
  return (
    <Card title={t("Try it")} action={done ? <Badge tone="go">{t("Done")}</Badge> : task.practice ? <Badge tone="info">{t("Practice data")}</Badge> : undefined}>
      <div className="lr-card">
        <p>{task.instruction}</p>
        {done ? null : task.kind === "attest" ? (
          <>
            <label className="lr-opt"><input type="checkbox" checked={sure} onChange={(e) => setSure(e.target.checked)} /><span>{task.statement ?? t("I have done this.")}</span></label>
            <span className="lr-row"><Button variant="primary" disabled={!sure || busy} title={t("Confirm that you have done this task")} onClick={() => void check({ attested: true })}>{t("Confirm")}</Button></span>
          </>
        ) : (
          <span className="lr-row">
            <Button variant="primary" title={t("Open the screen where you do this task")} onClick={() => void open()}>{t("Open task")}</Button>
            <Button variant="secondary" disabled={busy} title={t("Check that you have done the task")} onClick={() => void check({})}>{t("Check my work")}</Button>
          </span>
        )}
      </div>
    </Card>
  );
}

function CheckCard({ m, onDone }: { m: CourseModule; onDone: () => void }) {
  const toast = useToast();
  const [att, setAtt] = useState<AttemptPayload | null>(null);
  const [answers, setAnswers] = useState<Answers>({});
  const [res, setRes] = useState<AttemptResult | null>(null);
  const [busy, setBusy] = useState(false);
  const begin = async () => {
    setBusy(true); setRes(null);
    try { const p = await startCheck(m.key); setAtt(p); setAnswers(p.answers ?? {}); }
    catch (e) {
      const err = academyError(e);
      toast(err?.code === "video_not_done" ? t("Watch the video or read the transcript first.") : err?.code === "check_pool_too_small" ? t("This check is not ready yet.") : t("The check could not start."), "bad");
    } finally { setBusy(false); }
  };
  const send = async () => {
    if (!att) return;
    setBusy(true);
    try { const r = await submitAttempt(att.attempt_id, answers); setRes(r); setAtt(null); if (r.passed) onDone(); }
    catch { toast(t("Could not send your answers."), "bad"); } finally { setBusy(false); }
  };
  const ready = att ? att.questions.every((x) => isAnswered(x, answers[x.key])) : false;
  return (
    <Card title={t("Knowledge check")} action={m.progress.check_passed ? <Badge tone="go">{t("Passed")}</Badge> : undefined}>
      <div className="lr-card">
        {!att && !res ? (
          <>
            <p className="mx-muted">{t("Three questions. Get them all right to finish this module. You can try again as often as you like.")}</p>
            <span className="lr-row"><Button variant={m.progress.check_passed ? "ghost" : "primary"} disabled={busy} title={t("Start the three question check")} onClick={() => void begin()}>{m.progress.check_passed ? t("Take it again") : t("Start check")}</Button></span>
          </>
        ) : null}
        {att ? (
          <>
            {att.questions.map((x, i) => <QuestionCard key={x.key} question={x} number={i + 1} total={att.questions.length} value={answers[x.key]} onChange={(v) => setAnswers((a) => ({ ...a, [x.key]: v }))} />)}
            <span className="lr-row"><Button variant="primary" disabled={!ready || busy} title={ready ? t("Send your answers") : t("Answer every question first")} onClick={() => void send()}>{t("Submit answers")}</Button></span>
          </>
        ) : null}
        {res ? (
          <>
            <p role="status"><Badge tone={res.passed ? "go" : "stop"}>{res.passed ? t("Passed") : t("Not yet")}</Badge> {t("{c} of {n} right", { c: res.correct, n: res.total })}</p>
            {!res.passed ? <span className="lr-row"><Button variant="primary" title={t("Try the check again with new questions")} onClick={() => void begin()}>{t("Try again")}</Button></span> : null}
          </>
        ) : null}
      </div>
    </Card>
  );
}
