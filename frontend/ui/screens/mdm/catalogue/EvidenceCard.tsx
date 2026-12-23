"use client";

/**
 * "Field and document evidence": when SAP change documents and open documents were last read for a system, how far back each
 * table family reaches and what could not be read. Reading is one run per system; it never writes to SAP.
 */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { getCurrentEvidence, OPEN_EVIDENCE, startEvidenceRun, type CoverageStatus, type TableCoverage } from "@/lib/api/v2/process-evidence";
import { errorSentence } from "@/lib/api/v2/client";
import { useFixture } from "@/lib/api/v2/fixture";
import { formatDate } from "@/lib/format";
import { roleReason, useCan } from "@/lib/permissions";
import { whole } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { Badge, Button, Card, DataTable, EmptyState, ErrorState, Hairline, Skeleton, useToast } from "@/ui/kit";
import { EvidenceLine } from "./EvidenceLine";

const FAMILIES: { id: string; label: () => string; tables: string[] }[] = [
  { id: "changes", label: () => t("Change documents"), tables: ["CDHDR", "CDPOS"] },
  { id: "purchasing", label: () => t("Purchasing documents"), tables: ["EKKO", "EKPO", "EKBE", "EBAN"] },
  { id: "sales", label: () => t("Sales documents"), tables: ["VBAK", "VBAP", "LIKP", "LIPS", "VBRK", "VBRP"] },
  { id: "finance", label: () => t("Open items and invoices"), tables: ["BSIK", "BSID", "RBKP"] },
  { id: "production", label: () => t("Production orders"), tables: ["AUFK", "AFKO"] },
  { id: "stock", label: () => t("Stock"), tables: ["MARD", "MBEW"] },
];
const STATUS: Record<CoverageStatus, () => string> = {
  ok: () => t("Read"), partial: () => t("Read in part"), not_read: () => t("Not read"), not_in_dictionary: () => t("Not in the dictionary"), not_licensed: () => t("Not licensed"),
};
const TONE: Record<CoverageStatus, "go" | "watch" | "stop" | "neutral"> = { ok: "go", partial: "watch", not_read: "stop", not_in_dictionary: "neutral", not_licensed: "neutral" };

interface Family { id: string; label: string; status: CoverageStatus; rows: number | null; from: string | null; reason: string | null }
/** One row per family: the worst status of its tables, the rows read, and the latest window start (the youngest reach). */
function families(cov: Record<string, TableCoverage>): Family[] {
  const rank: CoverageStatus[] = ["ok", "partial", "not_licensed", "not_in_dictionary", "not_read"];
  return FAMILIES.map((f) => {
    const hit = f.tables.map((x) => cov[x]).filter(Boolean);
    const worst = hit.reduce<CoverageStatus>((w, c) => (rank.indexOf(c.status) > rank.indexOf(w) ? c.status : w), "ok");
    const status: CoverageStatus = hit.length ? worst : "not_read";
    const froms = hit.map((c) => c.from).filter((x): x is string => !!x).sort();
    return { id: f.id, label: f.label(), status, rows: status === "not_read" ? null : hit.reduce((a, c) => a + (c.rows ?? 0), 0), from: froms.length ? froms[froms.length - 1] : null, reason: hit.find((c) => c.reason)?.reason ?? null };
  });
}

export function EvidenceCard({ systemId }: { systemId: string }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan()("run_process_discovery");
  const [busy, setBusy] = useState(false);
  const q = useQuery({
    queryKey: ["v2", "process-evidence", fx, systemId], queryFn: () => getCurrentEvidence(systemId), enabled: !!systemId, retry: false,
    refetchInterval: (s) => (s.state.data?.run && OPEN_EVIDENCE.includes(s.state.data.run.status) ? 4000 : false),
  });
  const read = async () => {
    setBusy(true);
    try { await startEvidenceRun(systemId); toast(t("The read has started."), "good"); await qc.invalidateQueries({ queryKey: ["v2", "process-evidence"] }); }
    catch (e) { toast(errorSentence(e, t("The read could not be started.")), "bad"); } finally { setBusy(false); }
  };
  const act = <Button variant="primary" disabled={!can || busy} title={can ? t("Read the change documents and open documents of this system") : roleReason("run_process_discovery")} onClick={() => void read()}>{t("Read now")}</Button>;
  const title = t("Field and document evidence");
  if (!systemId || q.isPending) return <Card title={title}><Skeleton lines={3} label={t("Loading the evidence")} /></Card>;
  if (q.isError || !q.data) return <Card title={title}><ErrorState heading={t("The evidence could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /></Card>;
  const { run, stale } = q.data;
  if (!run) return <Card title={title}><EmptyState heading={t("No field and document evidence yet")} body={t("Read it once to see who changes which field, and which open documents a change would touch.")} action={act} /></Card>;
  const running = OPEN_EVIDENCE.includes(run.status);
  const rows = families(run.coverage);
  return (
    <Card title={title} sub={run.evidence_date ? t("Last read on {date}", { date: formatDate(run.evidence_date, "date") }) : t("Reading now")} action={act}>
      <Hairline label={t("Reading the evidence")} items={running ? [{ id: run.id, label: t("Field and document evidence"), pct: null, meta: run.status === "queued" ? t("Queued") : t("Working") }] : []} />
      {run.error ? <p role="alert">{run.error}</p> : null}
      <p className="mx-muted">
        {t("Change documents from {a}. Documents created from {b}.", { a: run.changedoc_from ? formatDate(run.changedoc_from, "date") : t("n/a"), b: run.doc_from ? formatDate(run.doc_from, "date") : t("n/a") })}
        {" "}{run.values_mode === "off" ? t("Old and new values are not stored.") : t("Old and new values are stored without the sensitive fields.")}
      </p>
      <DataTable<Family> label={t("Coverage by table family")} rows={rows} rowKey={(f) => f.id} height={Math.min(300, 60 + rows.length * 34)}
        columns={[
          { key: "f", label: t("Tables"), render: (f) => f.label },
          { key: "s", label: t("Coverage"), render: (f) => <Badge tone={TONE[f.status]}>{STATUS[f.status]()}</Badge> },
          { key: "n", label: t("Rows read"), align: "end", render: (f) => (f.status === "not_read" || f.rows == null ? "" : whole(f.rows)) },
          { key: "w", label: t("Window starts"), render: (f) => (f.from ? formatDate(f.from, "date") : f.status === "not_read" ? "" : t("No start date")) },
          { key: "r", label: t("Note"), render: (f) => f.reason ?? "" },
        ]} />
      <EvidenceLine evidence={{ run_id: run.id, date: run.evidence_date, from: run.doc_from }} stale={stale} />
    </Card>
  );
}
