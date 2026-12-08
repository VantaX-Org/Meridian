"use client";

import type { CourseModule } from "@/lib/api/v2/academy";
import { t } from "@/lib/v2/i18n";
import { Stepper, type Step } from "@/ui/kit";

const mark = (name: string, done: boolean) => `${name} ${done ? t("done") : t("to do")}`;

/** One line of marks under a module: Video, Task, Check. */
export function moduleHint(m: CourseModule): string {
  const p = m.progress;
  const parts = [m.video ? mark(t("Video"), p.video_done) : mark(t("Transcript"), p.video_done)];
  if (m.task.kind) parts.push(mark(t("Task"), p.task_done));
  parts.push(mark(t("Check"), p.check_passed));
  return parts.join(", ");
}

/** The modules of a course as a vertical stepper: done, the one to do now, then the rest. A locked module says which one to finish first. */
export function moduleSteps(modules: CourseModule[], href: (m: CourseModule) => string): { steps: Step[]; current: number } {
  const firstOpen = modules.findIndex((m) => !m.progress.completed && !m.progress.locked);
  const steps = modules.map((m, i): Step => {
    const p = m.progress;
    const state = p.completed ? "done" : p.locked ? "blocked" : i === firstOpen ? "current" : "todo";
    const prev = modules[i - 1];
    return {
      id: m.key, label: m.title, state,
      hint: p.locked ? t("Finish module {n} first", { n: prev ? prev.position : i }) : moduleHint(m),
      href: state === "done" || state === "current" ? href(m) : undefined,
    };
  });
  return { steps, current: Math.max(firstOpen, 0) };
}

export function ModuleSteps({ modules, href, label }: { modules: CourseModule[]; href: (m: CourseModule) => string; label: string }) {
  const { steps, current } = moduleSteps(modules, href);
  return <Stepper steps={steps} current={current} label={label} size="compact" />;
}

/** The three phases of one module: watch, try it, check. */
export function phaseSteps(m: CourseModule): { steps: Step[]; current: number } {
  const p = m.progress;
  const flags = [p.video_done, m.task.kind ? p.task_done : true, p.check_passed];
  const at = flags.findIndex((f) => !f);
  const steps: Step[] = [
    { id: "watch", label: t("Watch"), state: flags[0] ? "done" : at === 0 ? "current" : "todo" },
    { id: "try", label: t("Try it"), state: flags[1] ? "done" : at === 1 ? "current" : "todo", optional: !m.task.kind },
    { id: "check", label: t("Check"), state: flags[2] ? "done" : at === 2 ? "current" : "todo" },
  ];
  return { steps, current: Math.max(at, 0) };
}
