"use client";

import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { t } from "@/lib/v2/i18n";
import { DeniedState, EmptyState, ErrorState, Skeleton } from "@/ui/kit";

/** True when the failed read was refused for lack of access (HTTP 403). */
export function isDenied(error: unknown): boolean {
  const e = error as { response?: { status?: number }; status?: number } | null;
  return (e?.response?.status ?? e?.status) === 403;
}

/** One typed read, keyed by the fixture flag so fixture and live answers never mix. */
export function useMove<T>(key: readonly unknown[], fn: () => Promise<T>, enabled = true) {
  const fx = useFixture();
  return useQuery({ queryKey: ["ui", "move", fx, ...key], queryFn: fn, enabled, staleTime: 30_000, retry: false });
}

interface Q<T> { isLoading: boolean; isError: boolean; error: unknown; data: T | undefined; refetch: () => unknown }

/**
 * Skeleton while loading, the denied state on a 403, an error with a retry otherwise, and the body when data is there.
 * `isEmpty` swaps the body for an honest empty state that says what is missing and what to do.
 */
export function Panel<T>({ q, what, isEmpty, empty, children }: {
  q: Q<T>; what: string; isEmpty?: (d: T) => boolean; empty?: { heading: string; body?: string; action?: ReactNode }; children: (d: T) => ReactNode;
}) {
  if (q.isLoading) return <Skeleton lines={5} label={t("Loading")} />;
  if (q.isError && isDenied(q.error)) return <DeniedState heading={t("You do not have access to {what}", { what })} />;
  if (q.isError || q.data === undefined) return <ErrorState heading={t("{what} could not be loaded", { what })} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  if (isEmpty?.(q.data) && empty) {
    return <EmptyState heading={empty.heading} body={empty.body} action={empty.action} />;
  }
  return <>{children(q.data)}</>;
}
