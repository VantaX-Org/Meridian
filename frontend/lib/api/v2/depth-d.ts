/**
 * Direction D depth endpoints.
 *   POST /cleansing/queue/accept            (accept the suggested values held for me; item_ids narrows to rows)
 *   GET  /cleansing/queue/export?scope=     (my or the team's held fixes as Excel)
 *   GET  /work/analytics/by-country         (failing rows per rule split by the record's own country)
 *   GET  /migration/cycle                   (pull, export, fix, import, re-score, load: which are done, which is next)
 */
import { v2Download } from "./download";
import { v2Get, v2Send } from "./client";

export const acceptQueue = (itemIds?: string[]): Promise<{ accepted: number }> => v2Send("POST", "/cleansing/queue/accept", itemIds ? { item_ids: itemIds } : {});
export const exportQueueXlsx = (scope: "mine" | "team") => v2Download("/cleansing/queue/export", { scope }, `queue-${scope}.xlsx`);

export interface CountryShare { country: string; rows: number }
export interface RuleCountries { total: number; unknown: number; countries: CountryShare[] }
export interface ByCountry { version_id: string | null; rules: Record<string, RuleCountries>; truncated: boolean }
export const getByCountry = (module?: string): Promise<ByCountry> => v2Get("/work/analytics/by-country", { module });

export type CycleStepId = "pull" | "export" | "fix" | "import" | "rescore" | "load";
export interface CycleStep { step: CycleStepId; state: "done" | "current" | "waiting"; at: string | null }
export interface Cycle { steps: CycleStep[]; current: CycleStepId | null; to_fix: number; fixed: number }
export const getCycle = (): Promise<Cycle> => v2Get("/migration/cycle");
