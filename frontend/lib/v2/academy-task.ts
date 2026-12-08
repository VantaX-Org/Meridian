"use client";

import { useEffect, useRef, useSyncExternalStore } from "react";
import { usePathname, useSearchParams } from "next/navigation";
import { checkTask, type TaskKind } from "@/lib/api/v2/academy";
import { useFixture } from "@/lib/api/v2/fixture";
import { refreshAcademy } from "@/lib/v2/academy-queries";
import { useQueryClient } from "@tanstack/react-query";

/** The hands-on task a learner has opened and is doing elsewhere in the product. Kept per tab so a reload keeps it. */
export interface ActiveTask { moduleKey: string; course: string; title: string; kind: TaskKind; instruction: string }
const KEY = "m-academy-task";
const listeners = new Set<() => void>();

const read = (): string | null => { try { return window.sessionStorage.getItem(KEY); } catch { return null; } };
const parse = (raw: string | null): ActiveTask | null => { try { return raw ? (JSON.parse(raw) as ActiveTask) : null; } catch { return null; } };

export function setActiveTask(task: ActiveTask | null): void {
  try { if (task) window.sessionStorage.setItem(KEY, JSON.stringify(task)); else window.sessionStorage.removeItem(KEY); } catch { /* storage off: the task still runs, it just does not survive a reload */ }
  listeners.forEach((l) => l());
}

export function useActiveTask(): ActiveTask | null {
  const raw = useSyncExternalStore((cb) => { listeners.add(cb); return () => { listeners.delete(cb); }; }, read, () => null);
  return parse(raw);
}

/** The evidence a route task posts: where the learner is now. The server matches it against the task's rule. */
export function routeEvidence(pathname: string, search: URLSearchParams, at: Date = new Date()): { path: string; query: Record<string, string>; at: string } {
  const query: Record<string, string> = {};
  search.forEach((v, key) => { if (key !== "learn" && key !== "fixture") query[key] = v; });
  return { path: pathname, query, at: at.toISOString() };
}

/** True when a navigation can count toward the task: a route task is active and the learner has left the Learning screens. */
export const shouldCheck = (task: ActiveTask | null, pathname: string): task is ActiveTask => !!task && task.kind === "route" && !pathname.startsWith("/learn");

/** Watches navigation while a route task is open and reports each place the learner reaches; stops when the server says done. */
export function useTaskWatcher(onDone?: (task: ActiveTask) => void): void {
  const pathname = usePathname() ?? "";
  const search = useSearchParams();
  const task = useActiveTask();
  const qc = useQueryClient();
  const fx = useFixture();
  const last = useRef("");
  const q = search?.toString() ?? "";
  useEffect(() => {
    if (!shouldCheck(task, pathname)) return;
    const stamp = `${task.moduleKey}|${pathname}|${q}`;
    if (last.current === stamp) return;
    last.current = stamp;
    void checkTask(task.moduleKey, routeEvidence(pathname, new URLSearchParams(q))).then((r) => {
      if (!r.done) return;
      setActiveTask(null);
      void refreshAcademy(qc);
      onDone?.(task);
    }).catch(() => { /* a failed check is retried at the next navigation */ });
  }, [task, pathname, q, qc, fx, onDone]);
}
