/** Exposure from open documents (api/routes/exposure.py; spec W3 section 13.5). Amounts are stored document values per currency; none is converted or added across currencies. */
import { v2Get } from "./client";
import type { ByCurrency } from "./blast";
import type { EvidenceRef } from "./process-evidence";

export interface ExposureRow {
  metric: string; label?: string; kind: string; documents: number; by_currency: ByCurrency; amount: number | null; currency: string | null; check_ids: string[]; evidence_run_id?: string | null;
  /** `evidence_purged` when the snapshot behind the figure is gone, or `not_read` when the table was not read. */
  reason: string | null;
}
export interface ExposureList { evidence: EvidenceRef | null; rows: ExposureRow[] }
export interface ExposureDocument { doc_key: string; master_key: string; amount: number | null; currency: string | null; date: string | null; check_ids: string[]; cursor: string }
export const getExposure = (versionId: string): Promise<ExposureList> => v2Get("/insights/exposure", { version_id: versionId });
export const getExposureDocuments = (metric: string, versionId: string, limit = 50, after?: string): Promise<{ items: ExposureDocument[]; next: string | null }> =>
  v2Get(`/insights/exposure/${encodeURIComponent(metric)}/documents`, { version_id: versionId, limit, after });
