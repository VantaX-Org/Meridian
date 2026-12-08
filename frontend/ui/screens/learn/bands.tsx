"use client";

import { useState, useSyncExternalStore } from "react";
import { usePathname, useRouter } from "next/navigation";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { readPrefs, setPreferences } from "@/lib/preferences";
import { setActiveTask, useActiveTask, useTaskWatcher } from "@/lib/v2/academy-task";
import { useMyAcademy } from "@/lib/v2/academy-queries";
import { t } from "@/lib/v2/i18n";
import { Button, Sheet, useToast } from "@/ui/kit";

/** While a hands-on task is open: what to do, a way back to the module, and a way to drop it. */
export function TaskBand() {
  const task = useActiveTask();
  const fx = useFixture();
  const path = usePathname() ?? "";
  const toast = useToast();
  useTaskWatcher((done) => toast(t("Task done: {title}", { title: done.title }), "good"));
  if (!task || path.startsWith("/learn")) return null;
  return (
    <div className="mx-banner" data-tone="info" role="status">
      <p><strong>{t("Task")}</strong> {task.instruction}</p>
      <Button variant="secondary" href={withFixture(`/learn/${task.course}/${task.moduleKey}`, fx)} title={t("Go back to the module")}>{t("Back to the module")}</Button>
      <Button variant="ghost" title={t("Stop this task")} onClick={() => setActiveTask(null)}>{t("Stop")}</Button>
    </div>
  );
}

/** A quiet line when required training is unfinished. */
export function TrainingBand() {
  const fx = useFixture();
  const path = usePathname() ?? "";
  const me = useMyAcademy();
  const p = me.data?.path;
  if (!p || path.startsWith("/learn") || p.required_total === 0 || p.required_passed >= p.required_total) return null;
  return (
    <div className="mx-banner" data-tone="info" role="status">
      <p><strong>{t("Training")}</strong> {t("{n} of {total} required courses passed.", { n: p.required_passed, total: p.required_total })}</p>
      <Button variant="secondary" href={withFixture("/learn", fx)} title={t("Open your learning path")}>{t("Open learning")}</Button>
    </div>
  );
}

export function AcademyBands() {
  return <><TaskBand /><TrainingBand /></>;
}

const DAY = 86_400_000;

/** The first-sign-in prompt on Home: shown while required courses are unfinished and any snooze has lapsed. */
export function LearnWelcome() {
  const fx = useFixture();
  const router = useRouter();
  const me = useMyAcademy();
  const [open, setOpen] = useState(true);
  const lapsed = useSyncExternalStore(() => () => {}, () => { const u = readPrefs().academy_snooze_until; return !u || new Date(u).getTime() <= Date.now(); }, () => false);
  const p = me.data?.path;
  // Fixture (demo and e2e) sessions skip the prompt: a modal on home would block every scripted journey.
  const show = !fx && open && lapsed && !!p && p.required_total > 0 && p.required_passed < p.required_total;
  const snooze = (days: number) => { setPreferences({ academy_snooze_until: new Date(Date.now() + days * DAY).toISOString() }); setOpen(false); };
  return (
    <Sheet open={show} onClose={() => snooze(3)} label={t("Start your training")} closeLabel={t("Close")}>
      <div className="lr-stack">
        <p>{t("You have {n} required courses to finish. Each is short and ends with a certificate.", { n: p ? p.required_total - p.required_passed : 0 })}</p>
        <span className="lr-row">
          <Button variant="primary" title={t("Open your learning path")} onClick={() => { snooze(30); router.push(withFixture("/learn", fx)); }}>{t("Start now")}</Button>
          <Button variant="secondary" title={t("Ask me again in three days")} onClick={() => snooze(3)}>{t("Later")}</Button>
        </span>
      </div>
    </Sheet>
  );
}
