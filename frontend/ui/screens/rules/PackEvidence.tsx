"use client";

import { useState } from "react";
import { t } from "@/lib/v2/i18n";
import { formatDate, formatModuleName } from "@/lib/format";
import { usePolicyEvidence } from "@/lib/v2/step10-queries";
import { useVersionsPage } from "@/lib/v2/runs-queries";
import type { PolicyRuleEvidence } from "@/lib/api/v2/step10";
import { Badge, Button, DataTable, EmptyState, Field, FieldChip, Select, SeverityPill, Skeleton, type Column } from "@/ui/kit";
import type { Severity } from "@/ui/kit/SeverityStrip";
import { compactCount, pct, sevLabel } from "./format";

/** GET /policy-packs/{id}/evidence: per class of the pack, the rules that evidence it, now or at one run. */
export function PackEvidence({ packId, name }: { packId: string; name: string }) {
  const [open, setOpen] = useState(false);
  const [run, setRun] = useState("");
  const runs = useVersionsPage({ limit: 20 });
  const q = usePolicyEvidence(packId, run || null, open);
  const cols: Column<PolicyRuleEvidence>[] = [
    { key: "r", label: t("Rule"), render: (r) => <FieldChip code={r.check_id} description={r.name ?? t("No rule row for this check")} />, sort: (r) => r.check_id },
    { key: "m", label: t("Object"), render: (r) => (r.module ? <FieldChip code={r.module} description={formatModuleName(r.module)} /> : null) },
    { key: "s", label: t("Severity"), render: (r) => (r.severity ? <SeverityPill sev={r.severity as Severity} label={sevLabel(r.severity)} /> : null) },
    { key: "p", label: t("Pass rate"), align: "end", render: (r) => (r.measured ? pct(r.pass_rate) : <span className="mx-muted">{t("Not measured")}</span>), sort: (r) => r.pass_rate ?? -1 },
    { key: "f", label: t("Failing records"), align: "end", render: (r) => <span className="mx-num">{`${compactCount(r.failing_records)} / ${compactCount(r.total_records)}`}</span>, sort: (r) => r.failing_records },
  ];
  if (!open) return <Button variant="ghost" title={t("Show the rules that evidence each class of {name}", { name })} onClick={() => setOpen(true)}>{t("Show evidence")}</Button>;
  const runOptions = [{ value: "", label: t("Current state") }, ...(runs.data?.versions ?? []).map((v) => ({ value: v.id, label: v.label ?? `${t("Run")} ${v.run_number ?? ""} (${formatDate(v.run_at, "date")})` }))];
  return (
    <div className="mx-col">
      <div className="mx-rules-row">
        <Field label={t("Evidence as of")}><Select value={run} onChange={(e) => setRun(e.target.value)} options={runOptions} /></Field>
        <Button variant="ghost" title={t("Hide the evidence of {name}", { name })} onClick={() => setOpen(false)}>{t("Hide evidence")}</Button>
      </div>
      {q.isLoading ? <Skeleton lines={3} label={t("Loading evidence")} />
        : q.isError ? <p className="mx-muted">{t("The evidence could not be read.")}</p>
        : q.data?.classes.length ? q.data.classes.map((c) => (
          <div key={c.id} className="mx-col">
            <div className="mx-rules-row">
              <FieldChip code={c.id} description={c.label} />
              <span className="mx-muted">{c.authority}</span>
              {c.breached ? <Badge tone="stop">{t("Breached")}</Badge> : <Badge tone="go">{t("Not breached")}</Badge>}
            </div>
            {c.rules.length ? <DataTable label={t("Evidence of {label}", { label: c.label })} rows={c.rules} rowKey={(r) => r.check_id} columns={cols} height={200} />
              : <p className="mx-muted">{t("No rule evidences this class yet.")}</p>}
          </div>
        ))
        : <EmptyState heading={t("This pack has no classes.")} />}
    </div>
  );
}
