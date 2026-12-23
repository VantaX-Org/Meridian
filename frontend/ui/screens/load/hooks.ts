"use client";

/** The reads of the Load area that lib/api/next/load.ts does not cover. Each key holds the fixture flag so fixture and live data never mix. */
import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import * as cmp from "@/lib/api/v2/compare";
import * as mig from "@/lib/api/v2/migration";
import { getS4Readiness } from "@/lib/api/v2/s4";
import { getCertificates } from "@/lib/api/v2/step9";
import { getLoadPlan } from "@/lib/api/v2/load-plan";
import { listModuleFieldMappings } from "@/lib/api/v2/admin";
import { getWaves, getWaveCockpit } from "@/lib/api/v2/reports";
import * as sh from "@/lib/api/v2/shadow-load";
import * as rd from "@/lib/api/v2/readiness-forecast";
import * as co from "@/lib/api/v2/cutover";
import * as ev from "@/lib/api/v2/evidence";

const K = (fx: boolean, ...r: unknown[]) => ["ui", "load", fx, ...r] as const;

export const useLoadPlan = () => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "plan"), queryFn: () => getLoadPlan() }); };
export const useS4 = () => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "s4"), queryFn: getS4Readiness }); };
export const useCerts = (waveId: string | null) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "certs", waveId), queryFn: () => getCertificates(waveId as string), enabled: !!waveId }); };
export const useRun = (id: string) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "run", id), queryFn: () => mig.getMigrationRun(id) }); };
export const useRecon = (id: string) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "recon", id), queryFn: () => mig.getReconciliation(id), retry: false }); };
export const useRecords = (id: string, status: "load_fail" | "load_ready") => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "records", id, status), queryFn: () => mig.getMigrationRecords(id, status) }); };
export const useFieldMap = (module: string, dest: string) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "fieldmap", module, dest), queryFn: () => mig.getFieldMap(module, dest) }); };
export const useCustomerFields = (module: string) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "customer-fields", module), queryFn: () => listModuleFieldMappings(module) }); };
export const useValueMap = (module: string, field: string | null) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "valuemap", module, field), queryFn: () => mig.getValueMap(module, field as string), enabled: !!field }); };
export const useTemplateList = (module: string) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "templates", module), queryFn: () => mig.getTemplates(module) }); };
export const usePairs = () => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "pairs"), queryFn: cmp.getPairs }); };
export const usePairLatest = (id: string) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "pair", id), queryFn: () => cmp.getLatest(id), enabled: !!id }); };
export const usePairTrend = (id: string) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "pair-trend", id), queryFn: () => cmp.getTrend(id) }); };
export const useDiffs = (cid: string | null, q: cmp.DiffQuery) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "diffs", cid, q), queryFn: () => cmp.getDifferences(cid as string, q), enabled: !!cid }); };

export const invalidateLoad = (qc: import("@tanstack/react-query").QueryClient) => qc.invalidateQueries({ queryKey: ["ui", "load"] });

export const useWaves = () => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "waves"), queryFn: getWaves }); };
export const useCockpit = (id: string) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "cockpit", id), queryFn: () => getWaveCockpit(id) }); };

/** A 404 is an answer ("this run has no shadow run", "no runbook simulation yet"), not a failure. */
const orNone = <T,>(p: Promise<T>): Promise<T | null> => p.catch((e: unknown) => { if ((e as { response?: { status?: number } } | null)?.response?.status === 404) return null; throw e; });

export const useShadow = (runId: string) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "shadow", runId), queryFn: () => orNone(sh.getShadow(runId)), retry: false }); };
export const useShadowGroups = (runId: string, enabled: boolean) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "shadow-groups", runId), queryFn: () => sh.getShadowGroups(runId), enabled }); };
export const useLoadLogs = (runId: string) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "load-logs", runId), queryFn: () => sh.listLoadLogs(runId) }); };
export const useLearned = (enabled: boolean) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "shadow-learned"), queryFn: () => sh.getLearnedRules({ status: "active" }), enabled }); };

export const useReadiness = (waveId: string, dim: rd.Dimension) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "readiness", waveId, dim), queryFn: () => orNone(rd.getReadiness(waveId, dim)), retry: false }); };
export const useReadinessHistory = (waveId: string) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "readiness-history", waveId), queryFn: () => rd.getReadinessHistory(waveId), retry: false }); };
export const useStagePlan = (waveId: string) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "stage-plan", waveId), queryFn: () => rd.getStagePlan(waveId), retry: false }); };
export const useReadinessInsights = () => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "readiness-insights"), queryFn: rd.getReadinessInsights, retry: false }); };

export const useSteps = (waveId: string) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "cutover-steps", waveId), queryFn: () => co.getSteps(waveId), retry: false }); };
export const useSimulation = (waveId: string, enabled: boolean) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "cutover-sim", waveId), queryFn: () => orNone(co.getSimulation(waveId)), enabled, retry: false }); };

export const usePacks = (q: { run_id?: string; wave_id?: string }) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "packs", q), queryFn: () => ev.listPacks(q), retry: false }); };
export const usePack = (id: string | null) => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "pack", id), queryFn: () => ev.getPack(id as string), enabled: !!id, retry: false }); };
export const useSigningKeys = () => { const fx = useFixture(); return useQuery({ queryKey: K(fx, "signing-keys"), queryFn: ev.listKeys, retry: false }); };
