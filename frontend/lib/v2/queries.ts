"use client";

import { useCallback } from "react";
import { keepPreviousData, useQuery, type QueryClient } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { useCurrentUser } from "@/context/auth-context";
import type { Landscape } from "@/lib/api/v2/types";
import { currentLang, tx } from "./i18n";
import { getAttentionCount } from "@/lib/api/v2/attention";
import { getCounts, getLandscape, getObjectRules, getReceipt, getRunList, getStatus, getTopWork } from "@/lib/api/v2/landscape";

/** Query keys for the v2 reads. The fixture flag is part of every key, so fixture and live answers never mix. */
export const v2Keys = {
  all: ["v2"] as const,
  landscape: (fixture: boolean, run: string | null) => ["v2", "landscape", fixture, run] as const,
  status: (fixture: boolean) => ["v2", "status", fixture] as const,
  receiptRoot: ["v2", "receipt"] as const,
  receipt: (fixture: boolean, module: string, run: string | null) => ["v2", "receipt", fixture, module, run] as const,
  runs: (fixture: boolean) => ["v2", "runs", fixture] as const,
  counts: (fixture: boolean) => ["v2", "counts", fixture] as const,
  attentionCount: (fixture: boolean) => ["v2", "attention-count", fixture] as const,
  topWork: (fixture: boolean, limit: number) => ["v2", "top-work", fixture, limit] as const,
  rules: (fixture: boolean, module: string, run: string | null, rows: number) => ["v2", "rules", fixture, module, run, rows] as const,
};

const STALE = 30_000;

export function useLandscape(run: string | null) {
  const fixture = useFixture();
  // Object names come from the API in English; the interface's language names them (Materialstamm, 品目マスタ).
  const lang = currentLang();
  // The server already leaves out objects not assigned to the caller; the assigned set from /auth/me narrows it here too.
  const mine = useCurrentUser()?.objects;
  const select = useCallback((l: Landscape): Landscape => {
    const own = mine ? new Set(mine) : null;
    const objects = (own ? l.objects.filter((o) => own.has(o.module)) : l.objects).map((o) => (lang === "en" ? o : { ...o, label: tx(o.label) }));
    return { ...l, objects, cells: own ? l.cells.filter((c) => own.has(c.module)) : l.cells };
  }, [lang, mine]);
  return useQuery({ queryKey: v2Keys.landscape(fixture, run), queryFn: () => getLandscape(run), staleTime: STALE, select });
}

export function useStatus() {
  const fixture = useFixture();
  return useQuery({ queryKey: v2Keys.status(fixture), queryFn: getStatus, staleTime: STALE });
}

export function useReceipt(module: string, run: string | null, enabled = true) {
  const fixture = useFixture();
  return useQuery({ queryKey: v2Keys.receipt(fixture, module, run), queryFn: () => getReceipt(module, run), staleTime: STALE, retry: false, enabled });
}

export function useRunList() {
  const fixture = useFixture();
  return useQuery({ queryKey: v2Keys.runs(fixture), queryFn: () => getRunList(8), staleTime: 60_000 });
}

export function useCounts() {
  const fixture = useFixture();
  return useQuery({ queryKey: v2Keys.counts(fixture), queryFn: getCounts, staleTime: STALE, refetchInterval: fixture ? false : 60_000 });
}

/** The Rail's Fix badge: open attention items of every severity (GET /attention/count). */
export function useAttentionCount() {
  const fixture = useFixture();
  return useQuery({ queryKey: v2Keys.attentionCount(fixture), queryFn: getAttentionCount, staleTime: STALE, refetchInterval: fixture ? false : 60_000, retry: false });
}

export function useTopWork(limit = 5, enabled = true) {
  const fixture = useFixture();
  return useQuery({ queryKey: v2Keys.topWork(fixture, limit), queryFn: () => getTopWork(limit), staleTime: STALE, enabled });
}

export function useObjectRules(module: string, run: string | null, rows = 0) {
  const fixture = useFixture();
  return useQuery({ queryKey: v2Keys.rules(fixture, module, run, rows), queryFn: () => getObjectRules(module, run, rows || undefined), staleTime: STALE, placeholderData: keepPreviousData });
}

/**
 * After a change: every v2 read that could show it (the ledger, its counts, the map's open-work badge, the top bar)
 * is marked stale and the ones on screen refetch. The command line's results are left alone.
 */
export function refreshV2(qc: QueryClient): Promise<void> {
  return qc.invalidateQueries({ predicate: (q) => q.queryKey[0] === "v2" && q.queryKey[1] !== "command" });
}
