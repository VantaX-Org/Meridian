/**
 * Steward queue client (api/routes/cleansing_mode.py, prefix /api/v1/cleansing).
 *   GET  /cleansing/queue?scope=mine|team  (fixes held for a person: rule, field, current and proposed value, why held)
 *   GET  /cleansing/team                   (people with their open fix counts)
 *   GET  /cleansing/gaps                   (objects in Auto or Manual with no steward, and how many held fixes have no owner)
 *   POST /cleansing/allocate               (hands held fixes to a person)
 *   POST /cleansing/batches/{id}/undo-auto (reverts one batch the engine applied on its own)
 */
import { v2Get, v2Send } from "./client";

export type QueueScope = "mine" | "team";

export interface QueueItem {
  id: string;
  batch_id: string | null;
  batch_name: string | null;
  module: string;
  check_id: string;
  record_key: string;
  field: string | null;
  current_value: string | null;
  proposed_value: string | null;
  proposal_source: string | null;
  confidence: number | null;
  basis: string | null;
  assigned_to: string | null;
  assignee_email: string | null;
  assigned_at: string | null;
  assigned_by: string | null;
  mode: "manual" | "auto";
}
export interface StewardQueueList { scope: QueueScope; items: QueueItem[] }
export const getStewardQueue = (scope: QueueScope, limit = 200): Promise<StewardQueueList> => v2Get("/cleansing/queue", { scope, limit });

export interface TeamMember { id: string; name: string | null; email: string | null; manager_id: string | null; is_active: boolean; open_fixes: number }
export const getStewardTeam = (): Promise<{ members: TeamMember[] }> => v2Get("/cleansing/team");

export interface GapObject { module: string; mode: "manual" | "auto"; has_steward: boolean; unrouted: number }
export const getStewardGaps = (): Promise<{ objects: GapObject[] }> => v2Get("/cleansing/gaps");

export const postAllocate = (itemIds: string[], toUser: string): Promise<{ allocated: number; skipped: number; to_user: string }> =>
  v2Send("POST", "/cleansing/allocate", { item_ids: itemIds, to_user: toUser });

export const postUndoAuto = (batchId: string): Promise<{ id: string; undone: number }> =>
  v2Send("POST", `/cleansing/batches/${encodeURIComponent(batchId)}/undo-auto`, {});
