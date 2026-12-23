/**
 * Readiness forecast client (api/routes/readiness_forecast.py, prefix /api/v1; Wave 4 spec sections 6 and 9.2).
 * Throughput is records closed per calendar week from the decision ledger, never per person.
 */
import { v2Get, v2Send } from "./client";

export type Dimension = "object" | "org_unit" | "process";
export type ForecastStatus = "ready" | "on_track" | "at_risk" | "will_miss" | "not_converging" | "no_history" | "no_deadline";
export type OpenClass = "rule" | "decision" | "load";
export type Stage = "mock1" | "mock2" | "dress" | "cutover";
export const STAGES: readonly Stage[] = ["mock1", "mock2", "dress", "cutover"];

export interface ClassRate { remaining: number; closed_per_week: number; arrived_per_week: number; net_per_week: number; weeks: number | null }
export interface Forecast {
  status: ForecastStatus; exit_p50: string | null; exit_early: string | null; exit_late: string | null;
  deadline: string | null; deadline_stage: Stage | null; required_per_week: number | null; confidence: string | null;
  by_class: Record<OpenClass, ClassRate>; reasons: string[];
}
export interface ReadinessItem {
  ref: string; label: string; module: string | null; records: number; ready: number; score: number | null;
  open_rule: number; open_decision: number; open_load: number; forecast: Forecast | null;
  /** Process dimension only: the object with the lowest score among the process's objects. */
  weakest?: string | null;
}
export interface Readiness {
  taken_on: string | null; wave: { id: string; name: string; stage: string; min_readiness: number };
  deadline: { stage: Stage; date: string } | null; items: ReadinessItem[];
  total: { records: number; ready: number; score: number | null; open_rule: number; open_decision: number; open_load: number };
}
export interface ReadinessPoint { taken_on: string; score: number | null; open_rule: number; open_decision: number; open_load: number; exit_p50: string | null }
export interface StagePlanRow { stage: Stage; planned_start: string | null; planned_end: string | null; posting_date: string | null; parallel_loads: number; note: string | null; actual_start: string | null; actual_end: string | null }
export interface StagePlanInput { planned_start: string | null; planned_end: string | null; posting_date: string | null; parallel_loads: number; note: string | null }
export interface MissingObject { module: string; label: string; status: ForecastStatus; exit_p50: string | null }
export interface InsightsWave { wave_id: string; name: string; stage: string; deadline: { stage: Stage; date: string } | null; status: ForecastStatus; exit_p50: string | null; missing: MissingObject[] }

const wave = (id: string) => `/migration/waves/${encodeURIComponent(id)}`;

export const getReadiness = (waveId: string, dimension: Dimension, module?: string): Promise<Readiness> => v2Get(`${wave(waveId)}/readiness`, { dimension, module });
export const getReadinessHistory = (waveId: string, q: { module?: string; days?: number } = {}): Promise<{ items: ReadinessPoint[] }> => v2Get(`${wave(waveId)}/readiness/history`, q);
export const refreshReadiness = (waveId: string): Promise<{ job_id: string }> => v2Send("POST", `${wave(waveId)}/readiness/refresh`);
export const getStagePlan = (waveId: string): Promise<{ items: StagePlanRow[] }> => v2Get(`${wave(waveId)}/stage-plan`);
export const putStagePlan = (waveId: string, stage: Stage, body: StagePlanInput): Promise<StagePlanRow> => v2Send("PUT", `${wave(waveId)}/stage-plan/${stage}`, body);
export const getReadinessInsights = (): Promise<{ waves: InsightsWave[] }> => v2Get("/insights/readiness-forecast");
