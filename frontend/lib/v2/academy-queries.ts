"use client";

import { useQuery, type QueryClient } from "@tanstack/react-query";
import { getAttempt, getCourse, getMyAcademy } from "@/lib/api/v2/academy";
import { useFixture } from "@/lib/api/v2/fixture";

/** Every Academy read hangs under ["v2", "academy", fixture, ...] so one invalidation after a write refreshes them all. */
const k = (fixture: boolean, ...rest: unknown[]) => ["v2", "academy", fixture, ...rest] as const;

export const refreshAcademy = (qc: QueryClient): Promise<void> => qc.invalidateQueries({ queryKey: ["v2", "academy"] });

/** The learner's path, courses, electives and certificates. */
export function useMyAcademy(enabled = true) {
  const f = useFixture();
  return useQuery({ queryKey: k(f, "me"), queryFn: getMyAcademy, enabled, retry: false, staleTime: 15_000 });
}

export function useCourse(code: string) {
  const f = useFixture();
  return useQuery({ queryKey: k(f, "course", code.toUpperCase()), queryFn: () => getCourse(code), retry: false, staleTime: 5_000 });
}

/** An attempt: the open payload while it runs, the stored result once it is over. */
export function useAttempt(id: string) {
  const f = useFixture();
  return useQuery({ queryKey: k(f, "attempt", id), queryFn: () => getAttempt(id), retry: false, staleTime: Infinity });
}
