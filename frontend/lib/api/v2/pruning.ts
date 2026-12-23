/** Dormant records and variant pruning (api/routes/pruning.py; spec W3 section 13.4). Nothing here writes to SAP except an explicit draft batch. */
import { v2Get, v2Send } from "./client";
import type { ByCurrency } from "./blast";

export type DormantLevel = "record" | "extension" | "config_value";
export type DormantStatus = "candidate" | "proposed" | "approved" | "rejected" | "superseded";
export interface DormantCandidate {
  id: string; object: string; level: DormantLevel; table_name: string; object_id: string; org_key: string;
  created_on: string | null; last_activity_at: string | null; last_activity_kind: string | null;
  open_documents: number; blockers: Record<string, { documents: number; by_currency: ByCurrency }>; not_checked: string[];
  flagged: boolean; eligible: boolean; status: DormantStatus; decided_by_label: string | null; decision_note: string | null; batch_id: string | null;
  /** Set when a table the check needs was not read (goods movements): said, never a blocker. */
  gap_note: string | null;
}
export interface DormantCounts { total: number; eligible: number; blocked: number; months: number | null; by_object: Record<string, { eligible: number; blocked: number; total: number }>; by_level: Record<string, number>; by_status: Record<string, number> }
/** The run behind the list and the dormancy window (months) it was judged on. */
export interface DormantEvidence { run_id: string; evidence_date: string | null; doc_from: string | null; changedoc_from: string | null; dormant_months: number }
export interface DormantList { evidence: DormantEvidence | null; items: DormantCandidate[]; next: string | null; counts: DormantCounts }
export interface DormantQuery { object?: string; level?: DormantLevel; eligible?: boolean; status?: DormantStatus; limit?: number; after?: string }
export interface DormantDecision { updated: number; skipped: { id: string; reason: string }[] }

const seg = (v: string) => encodeURIComponent(v);
export const getDormant = (systemId: string, q: DormantQuery = {}): Promise<DormantList> => v2Get(`/systems/${seg(systemId)}/dormant`, { ...q });
export const proposeDormant = (ids: string[]): Promise<{ proposed: number; skipped: { id: string; reason: string }[] }> => v2Send("POST", "/dormant/propose", { ids });
export const decideDormant = (ids: string[], decision: "approve" | "reject", note: string): Promise<DormantDecision> => v2Send("POST", "/dormant/decide", { ids, decision, note });
export const draftDormantBatch = (ids: string[]): Promise<{ batch_id: string; items: { id: string; record_key: string; field: string; proposed_value: string }[]; skipped: { id: string; reason: string }[] }> => v2Send("POST", "/dormant/draft-batch", { ids });
