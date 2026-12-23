/**
 * Cutover simulation client (api/routes/cutover.py, prefix /api/v1; Wave 4 spec sections 7 and 9.3).
 * The runbook is a plan and a set of measured rehearsals; nothing here runs a step on SAP.
 */
import { v2Download } from "./download";
import { v2Get, v2Send } from "./client";
import type { Stage } from "./readiness-forecast";

export type StepKind = "extract" | "check" | "fix" | "analyse" | "export" | "load" | "reconcile" | "manual";
export const STEP_KINDS: readonly StepKind[] = ["extract", "check", "fix", "analyse", "export", "load", "reconcile", "manual"];
export type Verdict = "fits" | "tight" | "over" | "no_window" | "incomplete";
export type Scales = "none" | "records";

export interface Timing { id: string; stage: Stage; started_at: string; finished_at: string | null; seconds: number | null; records: number | null; ok: boolean | null; source: "auto" | "manual" | "log"; note: string | null }
export interface Step {
  id: string; seq: number; name: string; kind: StepKind; module: string | null; owner_label: string | null; depends_on: string[];
  auto: boolean; fixed_minutes: number | null; scales_with: Scales; in_window: boolean; timings: Timing[];
}
export interface StageSummary { stage: Stage; actual_start: string | null; actual_end: string | null; duration: number | null; steps_timed: number }
export interface StepBody { name: string; kind: StepKind; module: string | null; owner_label: string | null; depends_on: string[]; fixed_minutes: number | null; scales_with: Scales; in_window: boolean; seq?: number }
export interface SimStep {
  step_id: string; name: string; kind: StepKind; module: string | null; p50: number | null; low: number | null; high: number | null;
  /** A sentence: "rehearsal median and band", "planned, not measured", "override" or "unknown". */
  basis: string; confidence: string | null; start_offset: number | null; end_offset: number | null; slack: number | null; critical: boolean;
}
export interface Simulation {
  id: string | null; wave_id?: string; parallel_loads?: number; verdict: Verdict; window_seconds: number | null; duration_p50: number | null; duration_low: number | null; duration_high: number | null;
  gap_p50: number | null; gap_high: number | null; basis_stage: Stage | null; critical_path: string[]; steps: SimStep[]; preparation: SimStep[];
  biggest: { step_id: string; name: string; p50: number; share: number }[]; missing: { step_id: string; name: string }[]; volume: Record<string, number>; created_at: string | null;
}
export interface Overrides { durations?: Record<string, number>; parallel_loads?: number; exclude?: string[] }
export interface TimingBody { stage: Stage; started_at: string; finished_at?: string | null; ok?: boolean | null; note?: string | null }
/** A 422 on a cyclic dependency carries `cycle`, the names of the steps in the loop. */
export const cycleOf = (e: unknown): string[] | null => {
  const d = (e as { response?: { data?: { cycle?: unknown; detail?: { cycle?: unknown } } } } | null)?.response?.data;
  const c = d?.cycle ?? d?.detail?.cycle;
  return Array.isArray(c) ? c.map(String) : null;
};

const wave = (id: string) => `/migration/waves/${encodeURIComponent(id)}`;

export const getSteps = (waveId: string): Promise<{ items: Step[]; stages: StageSummary[] }> => v2Get(`${wave(waveId)}/cutover/steps`);
export const seedSteps = (waveId: string): Promise<{ added: number }> => v2Send("POST", `${wave(waveId)}/cutover/seed`);
export const createStep = (waveId: string, body: StepBody): Promise<Step> => v2Send("POST", `${wave(waveId)}/cutover/steps`, body);
export const patchStep = (id: string, body: Partial<StepBody>): Promise<Step> => v2Send("PATCH", `/migration/cutover/steps/${encodeURIComponent(id)}`, body);
export const removeStep = (id: string): Promise<void> => v2Send("DELETE", `/migration/cutover/steps/${encodeURIComponent(id)}`);
export const addTiming = (id: string, body: TimingBody): Promise<Timing> => v2Send("POST", `/migration/cutover/steps/${encodeURIComponent(id)}/timings`, body);
export const captureStage = (waveId: string, stage: Stage): Promise<{ job_id: string }> => v2Send("POST", `${wave(waveId)}/cutover/capture`, { stage });
export const getSimulation = (waveId: string): Promise<Simulation> => v2Get(`${wave(waveId)}/cutover/simulation`);
export const simulate = (waveId: string, overrides: Overrides, save: boolean): Promise<Simulation> => v2Send("POST", `${wave(waveId)}/cutover/simulate`, { overrides, save });
export const downloadRunbook = (waveId: string, fmt: "xlsx" | "pdf") => v2Download(`${wave(waveId)}/cutover/runbook.${fmt}`, undefined, `cutover_runbook_${waveId}.${fmt}`);
