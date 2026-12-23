"use client";

import { useState } from "react";
import { useQueries } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { getMatchPair } from "@/lib/api/v2/mdm";
import type { ReviewPairDetail } from "@/lib/api/match-review";
import type { CrossSystemList } from "@/lib/api/v2/mdm";
import { describeField } from "@/lib/v2/sap-fields";
import { useSurvivorship } from "@/lib/v2/mdm-queries";
import { t } from "@/lib/v2/i18n";
import { alphaOut } from "@/lib/v2/format";
import { Button, Card, EmptyState, ErrorState, Field, FieldChip, Skeleton } from "@/ui/kit";
import { roleReason, useCan } from "@/lib/permissions";
import { pct } from "./shared";
import { useEvidenceSystem } from "@/lib/v2/evidence";
import { OpenDocuments } from "@/ui/screens/work/OpenDocuments";
import { HeldMerge } from "@/ui/screens/work/MergeRequests";
import "./cluster-compare.css";

type Cluster = CrossSystemList["clusters"][number];
const show = (v: unknown): string => (v === null || v === undefined || v === "" ? "" : typeof v === "object" ? JSON.stringify(v) : String(v));
const WHY: Record<string, () => string> = {
  most_recent: () => t("Most recently changed value"),
  most_complete: () => t("Most complete value"),
  most_frequent: () => t("Value most records agree on"),
  trusted_source: () => t("Value from the trusted system"),
  chain: () => t("First filled value in the rule chain"),
  manual_override: () => t("Set by a steward"),
};

/** The survivor against every other record of one cluster, built from the stored pair details; nothing is guessed. */
export function ClusterCompare({ domain, clusters, busy, onMerge, onNotSame, onSideBySide }: {
  domain: string;
  clusters: Cluster[];
  busy: boolean;
  onMerge: (pairIds: string[], survivor: string) => void;
  onNotSame: (pairIds: string[]) => void;
  onSideBySide: (pairId: string) => void;
}) {
  const can = useCan();
  const fx = useFixture();
  const systemId = useEvidenceSystem();
  const [pick, setPick] = useState(clusters[0]?.id ?? "");
  const cl = clusters.find((c) => c.id === pick) ?? clusters[0];
  const rules = useSurvivorship(domain);
  const ids = cl?.pair_ids.slice(0, 8) ?? [];
  const details = useQueries({ queries: ids.map((id) => ({ queryKey: ["v2", "mdm", "pair", fx, id], queryFn: () => getMatchPair(id), staleTime: 30_000, retry: false })) });
  if (!cl) return <Card title={t("Compare the records in a cluster")}><EmptyState heading={t("No clusters to compare")} body={t("Every cluster across systems is merged, or matching has not found one yet.")} /></Card>;
  const loaded = details.filter((d) => d.data).map((d) => d.data as ReviewPairDetail);
  if (details.some((d) => d.isError)) return <Card title={t("Compare the records in a cluster")}><ErrorState heading={t("The cluster records could not be loaded")} retryLabel={t("Try again")} onRetry={() => details.forEach((d) => void d.refetch())} /></Card>;
  if (loaded.length < ids.length) return <Card title={t("Compare the records in a cluster")}><Skeleton lines={6} label={t("Loading the cluster records")} /></Card>;
  const fields = new Map<string, Record<string, unknown>>();
  for (const d of loaded) { fields.set(d.record_a.key, d.record_a.fields); fields.set(d.record_b.key, d.record_b.fields); }
  const survivor = loaded[0]?.default_survivor ?? cl.members[0]?.key ?? "";
  const others = [...fields.keys()].filter((k) => k !== survivor);
  const base = fields.get(survivor) ?? {};
  const names = Array.from(new Set([...Object.keys(base), ...others.flatMap((k) => Object.keys(fields.get(k) ?? {}))]));
  const score = (k: string) => loaded.find((d) => (d.a === survivor && d.b === k) || (d.b === survivor && d.a === k))?.total;
  const rule = (f: string) => rules.data?.find((r) => r.active && (r.field === f || f.endsWith(`-${r.field}`)));
  const open = loaded.filter((d) => !d.same_cluster).map((d) => d.id);
  const why = can("approve") ? undefined : roleReason("approve");
  return (
    <Card
      title={t("Compare the {n} records in this cluster", { n: fields.size })}
      sub={t("The surviving record takes the best value per field. A shaded cell differs from the survivor.")}
      action={<span className="mx-links">
        {clusters.length > 1 && (
          <Field label={t("Cluster")}>
            <select value={cl.id} onChange={(e) => setPick(e.target.value)}>{clusters.map((c) => <option key={c.id} value={c.id}>{c.members.slice(0, 2).map((m) => alphaOut(m.key)).join(", ")}</option>)}</select>
          </Field>
        )}
        <Button variant="secondary" disabled={busy || open.length === 0 || !can("approve")} title={why ?? t("Mark every open pair of this cluster as not a duplicate")} onClick={() => onNotSame(open)}>{t("Not the same company")}</Button>
        <Button variant="secondary" disabled={busy || loaded.length === 0} title={t("Open the first pair in the review queue to compare two records side by side")} onClick={() => onSideBySide(loaded[0].id)}>{t("Compare two side by side")}</Button>
        <Button variant="primary" disabled={busy || open.length === 0 || !can("approve")} title={why ?? t("Merge every record of this cluster into the survivor")} onClick={() => onMerge(open, survivor)}>{t("Merge into {survivor}", { survivor: alphaOut(survivor) })}</Button>
      </span>}
    >
      <HeldMerge match={cl.pair_ids} />
      {systemId ? others.map((k) => (
        <section key={k} className="mx-section" aria-label={t("Open documents of the record merged away")}>
          <p className="mx-cap">{t("Open documents of {key}, merged away if you merge", { key: alphaOut(k) })}</p>
          <OpenDocuments source={{ kind: "record", systemId, module: domain, recordKey: k }} />
        </section>
      )) : null}
      {names.length === 0 ? <EmptyState heading={t("No stored field values for these records")} body={t("Run matching again to store the compared values.")} /> : (
        <div className="mx-cc-scroll">
          <table className="mx-cc">
            <thead>
              <tr>
                <th>{t("Field")}</th><th>{t("Surviving record")}</th>
                {others.map((k) => <th key={k}>{t("Record")} <FieldChip code={alphaOut(k)} /></th>)}
                <th>{t("Why this value")}</th>
              </tr>
            </thead>
            <tbody>
              {names.map((f) => {
                const r = rule(f);
                return (
                  <tr key={f}>
                    <td><FieldChip code={f} description={describeField(f) ?? undefined} /></td>
                    <td className="mx-cc-win">{show(base[f]) || t("Blank")}</td>
                    {others.map((k) => { const v = show((fields.get(k) ?? {})[f]); return <td key={k} data-differs={v !== show(base[f]) ? "" : undefined}>{v || t("Blank")}</td>; })}
                    <td className="mx-cc-why">{r ? (WHY[r.rule_type]?.() ?? r.rule_type) : t("No survivorship rule for this field")}</td>
                  </tr>
                );
              })}
              <tr>
                <td>{t("Match to survivor")}</td><td className="mx-cc-win">{t("Survivor")}</td>
                {others.map((k) => { const s = score(k); return <td key={k}><b>{s === undefined ? t("n/a") : pct(s)}</b></td>; })}
                <td className="mx-cc-why">{t("Score of the stored pair between the two records")}</td>
              </tr>
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
