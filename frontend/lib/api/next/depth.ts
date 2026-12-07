/**
 * Depth views computed from one run's real findings (api/routes/depth.py). Every call needs the run.
 *   GET /depth/{module}/rule-heatmap?run_id=&by=plant|country   rule by plant or country, with the worst column per rule
 *   GET /depth/{module}/country-stack?run_id=                   failing records per country, split auto-fix and person
 *   GET /depth/{module}/paired?run_id=                          source, projected and actual score, waterfall, plant by dimension
 * An empty answer carries `reason`, the sentence that says why there is nothing to draw.
 */
import { useQuery } from "@tanstack/react-query";
import { v2Get } from "@/lib/api/v2/client";
import { useFixture } from "@/lib/api/v2/fixture";

export type HeatBy = "plant" | "country";

export interface HeatColumn { key: string; label: string; records: number }
export interface HeatRow {
  check_id: string;
  severity: string | null;
  field: string | null;
  failing: number;
  worst: { key: string; records: number } | null;
  cells: Record<string, number>;
}
export interface RuleHeatmap { by: HeatBy; run_id: string; sampled: boolean; truncated: boolean; columns: HeatColumn[]; rows: HeatRow[]; reason: string | null }

export interface StackCountry { country: string; auto: number; manual: number }
export interface CountryStack { countries: StackCountry[]; auto: number; manual: number; sampled: boolean; reason: string | null }

export interface WaterfallStep { kind: "total" | "delta"; label: string; value: number }
export interface PlantDim { plant: string; label: string; dimensions: Record<string, number>; total: number }
export interface PairedRun {
  comparison_id: string | null;
  source: number | null;
  projected: number | null;
  actual: number | null;
  actual_reason: string | null;
  projected_reason: string | null;
  reasons: Record<string, unknown>[];
  waterfall: WaterfallStep[];
  plants: PlantDim[];
  reason: string | null;
}

const STALE = 60_000;

export function useRuleHeatmap(module: string, runId: string | null, by: HeatBy) {
  const fx = useFixture();
  return useQuery({ queryKey: ["next", "depth", "heat", fx, module, runId, by], queryFn: () => v2Get<RuleHeatmap>(`/depth/${module}/rule-heatmap`, { run_id: runId, by }), enabled: !!module && !!runId, staleTime: STALE, retry: false });
}

export function useCountryStack(module: string, runId: string | null) {
  const fx = useFixture();
  return useQuery({ queryKey: ["next", "depth", "stack", fx, module, runId], queryFn: () => v2Get<CountryStack>(`/depth/${module}/country-stack`, { run_id: runId }), enabled: !!module && !!runId, staleTime: STALE, retry: false });
}

export function usePaired(module: string, runId: string | null) {
  const fx = useFixture();
  return useQuery({ queryKey: ["next", "depth", "paired", fx, module, runId], queryFn: () => v2Get<PairedRun>(`/depth/${module}/paired`, { run_id: runId }), enabled: !!module && !!runId, staleTime: STALE, retry: false });
}
