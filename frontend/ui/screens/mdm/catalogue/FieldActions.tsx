"use client";

/**
 * L6: the fields a process step creates, changes or deletes in SAP, read from change documents. It lists groups and counts, never
 * a user name. A create is logged once per record, not once per field.
 */
import { useQuery } from "@tanstack/react-query";
import { getFieldActions, type FieldAction, type FieldActionQuery, type FieldActionKind } from "@/lib/api/v2/field-usage";
import { useFixture } from "@/lib/api/v2/fixture";
import { formatDate } from "@/lib/format";
import { whole } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { DataTable, EmptyState, ErrorState, FieldChip, Skeleton } from "@/ui/kit";
import { EvidenceLine } from "./EvidenceLine";

const ACTION: Record<FieldActionKind, () => string> = { create: () => t("Created"), change: () => t("Changed"), delete: () => t("Deleted") };
const months = (from: string | null | undefined, to: string | null): number => {
  if (!from || !to) return 12;
  const a = new Date(from), b = new Date(to);
  return Math.max(1, (b.getFullYear() - a.getFullYear()) * 12 + b.getMonth() - a.getMonth());
};

export function FieldActions({ systemId, query }: { systemId: string; query: Pick<FieldActionQuery, "l5_id" | "tcode" | "table" | "field" | "outside_model"> }) {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["v2", "field-actions", fx, systemId, query], queryFn: () => getFieldActions(systemId, { ...query, limit: 200 }), enabled: !!systemId, retry: false });
  if (q.isPending) return <Skeleton lines={4} label={t("Loading field actions")} />;
  if (q.isError) return <ErrorState heading={t("The field actions could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const { evidence, items } = q.data;
  if (!evidence) return <EmptyState heading={t("No field and document evidence yet")} body={t("Read it once to see who changes which field, and which open documents a change would touch.")} />;
  if (!items.length) return <EmptyState heading={t("No field change was logged for this step")} body={t("Change documents of the last {n} months hold no change made in this step.", { n: months(evidence.from, evidence.date) })} />;
  return (
    <div className="mx-col">
      <DataTable<FieldAction> label={t("Field actions")} rows={items} rowKey={(a) => `${a.tcode}|${a.table}|${a.field}|${a.action}`} height={Math.min(260, 60 + items.length * 34)}
        columns={[
          { key: "f", label: t("Field"), sort: (a) => `${a.table}.${a.field}`, render: (a) => (a.field === "KEY" ? <span><FieldChip code={a.table} /> {t("The whole record")}</span> : <FieldChip code={`${a.table}.${a.field}`} />) },
          { key: "a", label: t("What happens"), sort: (a) => a.action, render: (a) => ACTION[a.action]() },
          { key: "t", label: t("Transaction"), sort: (a) => a.tcode, render: (a) => (a.tcode ? <FieldChip code={a.tcode} /> : t("None logged")) },
          { key: "e", label: t("Times"), align: "end", sort: (a) => a.events, render: (a) => whole(a.events) },
          { key: "r", label: t("Records"), align: "end", sort: (a) => a.records, render: (a) => whole(a.records) },
          { key: "g", label: t("User groups"), render: (a) => a.roles.map((r) => r.role_class).join(", ") },
          { key: "l", label: t("Last time"), sort: (a) => a.last_at ?? "", render: (a) => (a.last_at ? formatDate(a.last_at, "date") : t("n/a")) },
        ]} />
      {items.some((a) => a.action === "create") ? <p className="mx-muted">{t("SAP logs a creation per record, not per field.")}</p> : null}
      <EvidenceLine evidence={evidence} />
    </div>
  );
}
