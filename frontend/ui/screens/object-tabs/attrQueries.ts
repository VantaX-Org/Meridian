"use client";

import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { getAttrStatus, getObjectAttrs, listAttrItems, listAttrRuns } from "@/lib/api/v2/attributes";

/** A 404 means the server has no attribute extraction: the cards hide instead of showing an error. */
export const is404 = (e: unknown) => (e as { response?: { status?: number }; status?: number } | null)?.response?.status === 404 || (e as { status?: number } | null)?.status === 404;
const retry = (n: number, e: unknown) => !is404(e) && n < 1;

export function useAttrStatus() { const fx = useFixture(); return useQuery({ queryKey: ["attrs", fx, "status"], queryFn: getAttrStatus, retry }); }
export function useAttrRuns(module: string) { const fx = useFixture(); return useQuery({ queryKey: ["attrs", fx, "runs", module], queryFn: () => listAttrRuns(module), retry }); }
export function useAttrItems(runId: string | null, q: { target?: string; outcome?: string }) {
  const fx = useFixture();
  return useQuery({ queryKey: ["attrs", fx, "items", runId, q], queryFn: () => listAttrItems(runId as string, { status: "open", limit: 200, ...q }), enabled: !!runId, retry });
}
export function useObjectAttrs(module: string, key: string) { const fx = useFixture(); return useQuery({ queryKey: ["attrs", fx, "object", module, key], queryFn: () => getObjectAttrs(module, key), retry }); }
