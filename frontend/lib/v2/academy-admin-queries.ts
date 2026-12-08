"use client";

import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import * as api from "@/lib/api/academy-admin";

/** Reads for the admin Academy section. Keys sit under ["v2", "admin", fixture, "academy"], so useAct().run(..., ["academy"]) refreshes them all. */
const key = (f: boolean, ...rest: unknown[]) => ["v2", "admin", f, "academy", ...rest] as const;
const useRead = <T,>(k: readonly unknown[], fn: () => Promise<T>, enabled = true) => useQuery({ queryKey: k, queryFn: fn, staleTime: 15_000, retry: false, enabled });

export const useAcademyCatalogue = () => useRead(key(useFixture(), "catalogue"), api.getCatalogue);
export const useAcademyAssignments = () => useRead(key(useFixture(), "assignments"), api.getAssignments);
export const useAcademyMatrix = (q: api.MatrixQuery) => useRead(key(useFixture(), "matrix", q), () => api.getMatrix(q));
export const useAcademyUser = (id: string | null) => useRead(key(useFixture(), "user", id), () => api.getUserAttempts(id as string), !!id);
export const useAcademyAttempt = (id: string | null) => useRead(key(useFixture(), "attempt", id), () => api.getAttempt(id as string), !!id);
export const useAcademyReminderLog = () => useRead(key(useFixture(), "reminders"), api.getReminderLog);
