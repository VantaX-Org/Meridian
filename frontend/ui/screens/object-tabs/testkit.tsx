// Test-only helpers for the object sub-screens: a fake run context and a query result shape.
import { vi } from "vitest";
import type { ReactElement } from "react";
import { renderWithQuery } from "@/__tests__/render";
import type { VersionHead } from "@/lib/api/v2/runs";
import { AletheiaProvider } from "@/ui/kit";
import type { ObjectRun } from "@/ui/screens/object/useObjectRun";

export const MODULE = "material_master";

export function head(id: string, score: number, over: Partial<VersionHead> = {}): VersionHead {
  // i18n-ignore: test fixture data
  return { id, run_at: "2026-12-01T08:00:00Z", label: `Run ${id}`, run_number: 1, status: "complete", dqs_summary: { [MODULE]: { total_checks: 40, composite_score: score } }, metadata: { trigger: "manual" }, ...over };
}

export function fakeRun(over: Partial<ObjectRun> = {}): ObjectRun {
  return {
    // i18n-ignore: test fixture data
    systemId: "s1", systemName: "ECC production", module: MODULE, label: "Material", landscape: {} as ObjectRun["landscape"],
    heads: [], runsLoading: false, runsError: false, refetchRuns: vi.fn(), runId: "v1", run: null, previous: null,
    hrefWith: (p, extra) => (extra?.run ? `${p}?run=${extra.run}` : p),
    ...over,
  };
}

/** The fields a screen reads from a react-query result. */
export function q<T>(data: T | undefined, over: Record<string, unknown> = {}) {
  return { data, isLoading: false, isError: false, refetch: vi.fn(), ...over };
}

export const renderTab = (ui: ReactElement) => renderWithQuery(<AletheiaProvider>{ui}</AletheiaProvider>);
