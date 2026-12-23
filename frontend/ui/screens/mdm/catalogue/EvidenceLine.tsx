"use client";

import type { ReactNode } from "react";
import { formatDate } from "@/lib/format";
import type { EvidenceRef } from "@/lib/api/v2/process-evidence";
import { t } from "@/lib/v2/i18n";
import { Badge } from "@/ui/kit";

/**
 * The one line every view built on process evidence shows: when SAP was read and where the document window starts.
 * `stale` gives it the warn tone. With no evidence it renders `empty`, the empty state of the view that asked.
 */
export function EvidenceLine({ evidence, stale = false, empty = null }: { evidence: EvidenceRef | null | undefined; stale?: boolean; empty?: ReactNode }) {
  if (!evidence) return <>{empty}</>;
  const read = evidence.date ? formatDate(evidence.date, "date") : t("n/a");
  const start = evidence.from ?? evidence.doc_from;
  const from = start ? formatDate(start, "date") : null;
  return (
    <p className="mx-muted" data-tone={stale ? "warn" : undefined} data-testid="evidence-line">
      {stale ? <><Badge tone="watch">{t("Old")}</Badge>{" "}</> : null}
      {from ? t("From SAP data read on {date}. Documents created before {from} were not read.", { date: read, from }) : t("From SAP data read on {date}. The start of the window was not recorded.", { date: read })}
    </p>
  );
}
