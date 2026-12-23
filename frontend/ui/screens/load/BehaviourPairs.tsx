"use client";

/**
 * Configuration values paired by how they behave: two codes that act the same are matched even when their keys and names differ,
 * and two that share a name but act differently are flagged before anyone maps them. Behaviour is read from the attributes of the
 * configuration rows and, when both systems were read, from their documents.
 */
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import type { MatchRow } from "@/lib/api/config-pairing";
import { getConfigCompare } from "@/lib/api/v2/sys";
import { useFixture } from "@/lib/api/v2/fixture";
import { fixed } from "@/lib/v2/format";
import { t } from "@/lib/v2/i18n";
import { Badge, Card, DataTable, EmptyState, ErrorState, Field, FieldChip, Select, Sheet, Skeleton } from "@/ui/kit";

const share = (n: number | null | undefined) => (n == null ? t("n/a") : `${Math.round(n * 100)}%`);

/** The sheet of one row: what agrees, what differs and, when observed, the features of both systems side by side. */
function Detail({ row, onClose }: { row: MatchRow; onClose: () => void }) {
  const d = row.behaviour_detail;
  return (
    <Sheet open onClose={onClose} label={t("Behaviour of {a} and {b}", { a: row.source_value ?? row.source_key, b: row.target_value ?? row.target_key ?? "" })} closeLabel={t("Close")}>
      <div className="mx-col">
        <p>{row.conflict ? t("Same name, different behaviour: check before mapping.") : t("These two codes behave the same: score {score}.", { score: share(row.behaviour_score) })}</p>
        <div className="mx-split">
          <Card title={t("Attributes that agree")}>{d?.agree?.length ? <ul className="mx-list">{d.agree.map((a) => <li key={a}>{a}</li>)}</ul> : <p className="mx-muted">{t("None")}</p>}</Card>
          <Card title={t("Attributes that differ")}>{d?.differ?.length ? <ul className="mx-list">{d.differ.map((a) => <li key={a}>{a}</li>)}</ul> : <p className="mx-muted">{t("None")}</p>}</Card>
        </div>
        {d?.observed && d.features?.length ? (
          <DataTable label={t("Observed features")} rows={d.features} rowKey={(f) => f.feature} height={240}
            columns={[
              { key: "f", label: t("Feature"), render: (f) => f.feature },
              { key: "s", label: t("Source"), align: "end", render: (f) => (f.source == null ? t("n/a") : fixed(f.source, 2)) },
              { key: "t", label: t("Target"), align: "end", render: (f) => (f.target == null ? t("n/a") : fixed(f.target, 2)) },
              { key: "m", label: t("Alike"), align: "end", render: (f) => share(f.similarity) },
            ]} />
        ) : <p className="mx-muted">{t("Compared by configuration only: the target has no transactions yet.")}</p>}
      </div>
    </Sheet>
  );
}

export function BehaviourPairs({ systemId }: { systemId: string }) {
  const fx = useFixture();
  const [obj, setObj] = useState("");
  const [open, setOpen] = useState<MatchRow | null>(null);
  const overview = useQuery({ queryKey: ["v2", "config-compare", fx, systemId], queryFn: () => getConfigCompare(systemId), enabled: !!systemId, retry: false });
  const pick = obj || overview.data?.objects.find((o) => (o.behaviour_match ?? 0) > 0)?.object || overview.data?.objects[0]?.object || "";
  const rowsQ = useQuery({ queryKey: ["v2", "config-compare", fx, systemId, pick], queryFn: () => getConfigCompare(systemId, pick), enabled: !!pick, retry: false });
  const title = t("Configuration values by behaviour");
  if (!systemId || overview.isPending || (!!pick && rowsQ.isPending)) return <Card title={title}><Skeleton lines={4} label={t("Loading the pairing")} /></Card>;
  const bad = overview.isError || rowsQ.isError;
  if (bad) return <Card title={title}><ErrorState heading={t("The pairing could not be loaded")} retryLabel={t("Try again")} onRetry={() => { void overview.refetch(); void rowsQ.refetch(); }} /></Card>;
  const rows = (rowsQ.data?.rows ?? []).filter((r) => r.status === "behaviour_match" || r.conflict);
  const observed = rows.some((r) => r.behaviour_detail?.observed);
  return (
    <Card title={title} sub={t("Two codes are paired when they behave the same, and flagged when the same name hides a different behaviour.")}
      action={overview.data?.objects.length ? <Field label={t("Object")}><Select value={pick} onChange={(e) => setObj(e.target.value)} options={overview.data.objects.map((o) => ({ value: o.object, label: o.object }))} /></Field> : undefined}>
      {!rows.length ? <EmptyState heading={t("No behaviour match found")} body={t("A pair shows here when two codes behave the same, or share a name but not behaviour.")} /> : (
        <div className="mx-col">
          <DataTable<MatchRow> label={t("Pairs by behaviour")} rows={rows} rowKey={(r) => `${r.object}|${r.source_key}`} height={Math.min(300, 60 + rows.length * 34)} onSelect={setOpen}
            columns={[
              { key: "s", label: t("Source"), render: (r) => <FieldChip code={r.source_value ?? r.source_key} description={r.description ?? undefined} /> },
              { key: "t", label: t("Target"), render: (r) => (r.target_value ? <FieldChip code={r.target_value} /> : t("None")) },
              { key: "b", label: t("Status"), render: (r) => <span>{r.status === "behaviour_match" ? <Badge tone="go">{t("Behaves the same")}</Badge> : null}{r.conflict ? <Badge tone="watch">{t("Same name, different behaviour")}</Badge> : null}</span> },
              { key: "c", label: t("Score"), align: "end", sort: (r) => r.behaviour_score ?? -1, render: (r) => share(r.behaviour_score) },
              { key: "a", label: t("Attributes compared"), align: "end", render: (r) => (r.behaviour_detail ? (r.behaviour_detail.agree?.length ?? 0) + (r.behaviour_detail.differ?.length ?? 0) : "") },
            ]} />
          {!observed ? <p className="mx-muted">{t("Compared by configuration only: the target has no transactions yet.")}</p> : null}
        </div>
      )}
      {open ? <Detail row={open} onClose={() => setOpen(null)} /> : null}
    </Card>
  );
}
