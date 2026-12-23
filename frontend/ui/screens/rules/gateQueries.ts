"use client";

import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { gateMode, getReview, getThresholds, listReviews, type GateReview } from "@/lib/api/v2/rule-gate";
import { gatePasses } from "./gateText";

const is404 = (e: unknown) => (e as { response?: { status?: number } } | null)?.response?.status === 404;

/** Every review, newest first. `available` is false when the server has no sample review (404): the columns and counts then hide. */
export function useGateReviews() {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["rules", "gate", "reviews", fx], queryFn: () => listReviews({ limit: 500 }), retry: (n, e) => !is404(e) && n < 1 });
  const items: GateReview[] = q.data?.items ?? [];
  const find = (source: string, ref: string) => items.find((r) => r.source === source && r.source_ref === ref) ?? null;
  return { q, items, open: q.data?.open ?? 0, available: !(q.isError && is404(q.error)), find };
}

export function useGateReview(id: string) {
  const fx = useFixture();
  return useQuery({
    queryKey: ["rules", "gate", "review", fx, id], queryFn: () => getReview(id), retry: false,
    refetchInterval: (q) => (q.state.data?.status === "sampling" ? 2000 : false),
  });
}

export function useGateMode() {
  const fx = useFixture();
  return useQuery({ queryKey: ["rules", "gate", "thresholds", fx], queryFn: getThresholds, retry: false });
}

/** The reviews plus the mode: `blocks(review)` is true when the gate is on, there is a gate, and the rule has no passing review. */
export function useGate() {
  const g = useGateReviews();
  const m = useGateMode();
  const mode = gateMode(m.data?.mode);
  return { ...g, mode, blocks: (r: GateReview | null) => g.available && mode === "enforce" && !gatePasses(r) };
}
