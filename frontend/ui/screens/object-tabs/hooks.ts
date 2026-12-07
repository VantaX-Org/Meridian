"use client";

// Reads that the shared query files have a client for but no hook yet. Same fixture-keyed pattern as lib/v2/*-queries.ts.
import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { getBackAfterClean } from "@/lib/api/remediation";
import { getObjectAsOf } from "@/lib/api/v2/step10";
import { getProfile } from "@/lib/api/v2/profile";
import { EXTENSION_MODULES, getExtensions } from "@/lib/api/v2/extensions";
import { getSourceConfig } from "@/lib/api/v2/source-config";

/** Post-clean monitoring (record_history.py:282): records that were fixed and came back, by week and by rule. */
export function useBackAfterClean() {
  const fx = useFixture();
  return useQuery({ queryKey: ["b13", "back", fx], queryFn: () => getBackAfterClean(12), staleTime: 60_000, retry: false });
}

export function useAsOf(module: string, run: string | null) {
  const fx = useFixture();
  return useQuery({ queryKey: ["b13", "asof", fx, module, run], queryFn: () => getObjectAsOf(module, run as string), enabled: Boolean(run), staleTime: 60_000, retry: false });
}

/** The object's customer configuration as the source states it (api/routes/objects.py source-config). */
export function useSourceConfig(module: string, run: string | null) {
  const fx = useFixture();
  return useQuery({ queryKey: ["b13", "source-config", fx, module, run], queryFn: () => getSourceConfig(module, run), enabled: Boolean(run), staleTime: 60_000, retry: false });
}

export function useProfile(versionId: string | null, module: string) {
  const fx = useFixture();
  return useQuery({ queryKey: ["b13", "profile", fx, versionId, module], queryFn: () => getProfile(versionId as string, module), enabled: Boolean(versionId), staleTime: 60_000, retry: false });
}

/** Extension deltas of a run (objects.py extensions); off for modules without plant, company or sales area extensions. */
export function useExtensions(runId: string | null, module: string, record: string | null) {
  const fx = useFixture();
  return useQuery({ queryKey: ["b13", "extensions", fx, runId, module, record], queryFn: () => getExtensions(module, runId as string, record), enabled: Boolean(runId) && EXTENSION_MODULES.includes(module), staleTime: 60_000, retry: false });
}
