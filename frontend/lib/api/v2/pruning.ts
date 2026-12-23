/** Dormant records and variant pruning (api/routes/pruning.py; spec W3 section 13.4). Nothing here writes to SAP except an explicit draft batch. */
import { v2Get, v2Send } from "./client";
import type { ByCurrency } from "./blast";
import type { EvidenceRef } from "./process-evidence";

export type DormantLevel = "record" | "extension" | "config_value";
export type DormantStatus = "candidate" | "proposed" | "approved" | "rejected" | "superseded";
export interface DormantCandidate {
  id: string; object: string; level: DormantLevel; table: string; object_id: string; org_key: string;
  created_on: string | null; last_activity_at: string | null; last_activity_kind: string | null;
  open_documents: number; blockers: Record<string, { documents: number; by_currency: ByCurrency }>; not_checked: string[];
  flagged: boolean; eligible: boolean; status: DormantStatus; decided_by_label: string | null; decision_note: string | null; batch_id: string | null;
}
export interface DormantCounts { by_object?: Record<string, { eligible: number; blocked: number; total: number }>; eligible?: number; blocked?: number; total?: number; months?: number }
export interface DormantList { evidence: EvidenceRef | null; items: DormantCandidate[]; next: string | null; counts: DormantCounts }
export interface DormantQuery { object?: string; level?: DormantLevel; eligible?: boolean; status?: DormantStatus; limit?: number; after?: string }
export interface DormantDecision { updated: number; skipped: { id: string; reason: string }[] }

const seg = (v: string) => encodeURIComponent(v);
export const getDormant = (systemId: string, q: DormantQuery = {}): Promise<DormantList> => v2Get(`/systems/${seg(systemId)}/dormant`, { ...q });
export const proposeDormant = (ids: string[]): Promise<{ proposed: number; skipped: unknown }> => v2Send("POST", "/dormant/propose", { ids });
export const decideDormant = (ids: string[], decision: "approve" | "reject", note: string): Promise<DormantDecision> => v2Send("POST", "/dormant/decide", { ids, decision, note });
export const draftDormantBatch = (ids: string[]): Promise<{ batch_id: string; items: number }> => v2Send("POST", "/dormant/draft-batch", { ids });
