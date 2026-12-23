/** Value mapping by behaviour (api/routes/value_behaviour.py; spec W3 section 13.4). */
import { v2Get, v2Send } from "./client";

export type MatchBasis = "key" | "name" | "behaviour" | "manual";
export interface BehaviourRow {
  field: string; source_value: string; target_value: string | null; basis: MatchBasis; behaviour_score: number | null; attributes_compared: number; conflict: boolean;
  /** Attributes that agree and differ, by name, and the observed features when both systems were read. */
  detail: { agree?: string[]; differ?: string[]; observed?: boolean; features?: { feature: string; source: number | null; target: number | null; similarity: number | null }[] } | null;
}
export interface BehaviourList { target: { system_id: string | null; label: string; baseline: boolean } | null; observed: boolean; items: BehaviourRow[] }
export const getValueBehaviour = (systemId: string, field?: string): Promise<BehaviourList> => v2Get(`/value-behaviour/${encodeURIComponent(systemId)}`, { field });
export const proposeValueBehaviour = (systemId: string, min_score = 0.85): Promise<{ proposed: number; skipped: number; conflicts: number }> => v2Send("POST", `/value-behaviour/${encodeURIComponent(systemId)}/propose`, { min_score });
