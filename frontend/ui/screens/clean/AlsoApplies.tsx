"use client";

import type { BatchPropagation } from "@/lib/api/v2/batches";
import { whole } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { useRuleText } from "@/lib/v2/sys-queries";
import { Button, Card, DataTable, FieldChip } from "@/ui/kit";

/** The other extensions and confirmed duplicates that share a fix; the same card in Remediation (per batch) and the cleaning queue (per proposal). */
export function AlsoApplies({ name, data, onClose }: { name: string; data: BatchPropagation; onClose: () => void }) {
  const ruleText = useRuleText();
  return (
    <Card title={t("Also applies to {n} extensions / {d} duplicates", { n: whole(data.extensions), d: whole(data.duplicates) })}
      sub={t("Approving {name} queues these as linked fixes for the maker-checker.", { name })}
      action={<Button variant="ghost" title={t("Close the list")} onClick={onClose}>{t("Close")}</Button>}>
      {data.items.length === 0 ? <p className="mx-muted">{t("No other extension or duplicate has the same defect.")}</p> : (
        <DataTable label={t("Linked fixes")} rows={data.items} rowKey={(i) => `${i.parent_item_id}|${i.record_key}|${i.field ?? ""}`}
          columns={[
            { key: "r", label: t("Record"), render: (i) => i.record_key },
            { key: "f", label: t("Field"), render: (i) => (i.field ? <FieldChip code={i.field} description={ruleText(i.check_id)} /> : i.check_id) },
            { key: "v", label: t("Proposed value"), render: (i) => i.proposed_value ?? t("Blank") },
            { key: "w", label: t("Via"), render: (i) => (i.via === "duplicate" ? t("Confirmed duplicate") : t("Extension")) },
          ]} />
      )}
    </Card>
  );
}
