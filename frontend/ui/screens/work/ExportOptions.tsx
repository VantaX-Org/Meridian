"use client";

import { useState } from "react";
import type { ExportQuery } from "@/lib/api/v2/work";
import { t } from "@/lib/v2/i18n";
import { Field, Select } from "@/ui/kit";
import { sevLabel } from "@/ui/screens/object-tabs/Records";
import "../runs/runs.css";

/** Which records a fix-sheet export holds: the status and severity filters GET /work/export takes. Open, every severity by default. */
export function useExportOptions() {
  const [status, setStatus] = useState("open");
  const [severity, setSeverity] = useState("");
  const query: Pick<ExportQuery, "status" | "severity"> = { status, ...(severity ? { severity } : {}) };
  return { status, setStatus, severity, setSeverity, query };
}

/** `status` off for exports that hold only one status (the sign-off register). */
export function ExportOptions({ o, status = true }: { o: ReturnType<typeof useExportOptions>; status?: boolean }) {
  return (
    <div className="rn-stack" data-testid="export-options">
      {status ? (
        <Field label={t("Which records")}>
          <Select value={o.status} onChange={(e) => o.setStatus(e.target.value)} title={t("Open records are the ones not fixed or signed off yet.")}
            options={[{ value: "open", label: t("Open records") }, { value: "to_fix", label: t("Only those still to fix") }, { value: "all", label: t("All records, fixed ones too") }]} />
        </Field>
      ) : null}
      <Field label={t("Severity")}>
        <Select value={o.severity} onChange={(e) => o.setSeverity(e.target.value)} title={t("Keep only the records that fail a rule of this severity.")}
          options={[{ value: "", label: t("Every severity") }, { value: "blocking", label: t("Critical and high") }, ...["critical", "high", "medium", "low"].map((s) => ({ value: s, label: sevLabel(s) }))]} />
      </Field>
    </div>
  );
}
