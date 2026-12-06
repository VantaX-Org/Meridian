"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { getMatchClusters, getMatchPair, mergePair } from "@/lib/api/v2/mdm";
import { bulkMergePairs } from "@/lib/api/v2/mdm-extra";
import { describeField } from "@/lib/v2/sap-fields";
import { t } from "@/lib/v2/i18n";
import { Button, Card, Confirm, DataTable, EmptyState, ErrorState, Field, Input, PairCompare, Skeleton, ToneBars, type Survivor } from "@/ui/kit";
import { pct, useAct } from "./shared";
import { roleReason, useCan } from "@/lib/permissions";

const BANDS = [
  { key: "95", min: 0.95, max: 2 },
  { key: "90", min: 0.9, max: 0.95 },
  { key: "85", min: 0.85, max: 0.9 },
  { key: "0", min: 0, max: 0.85 },
] as const;
const bandLabel = (k: string) => (k === "95" ? t("95% and above") : k === "90" ? t("90% to 95%") : k === "85" ? t("85% to 90%") : t("Below 85%"));

type Cluster = Awaited<ReturnType<typeof getMatchClusters>>["clusters"][number];

/** Duplicate clusters of one object: score distribution, a cluster list, field by field compare with a survivor pick per field, bulk merge. */
export function MatchBoard({ domain }: { domain: string }) {
  const can = useCan();
  const fx = useFixture();
  const { act, busy } = useAct();
  const [sel, setSel] = useState<Cluster | null>(null);
  const [band, setBand] = useState<string | null>(null);
  const [choice, setChoice] = useState<Record<string, Survivor | undefined>>({});
  const [reason, setReason] = useState("");
  const [bulk, setBulk] = useState(false);
  const clusters = useQuery({ queryKey: ["v2", "mdm", "clusters", fx, domain], queryFn: () => getMatchClusters(domain), staleTime: 30_000, retry: false });
  const pairId = sel?.pair_ids[0];
  const pair = useQuery({ queryKey: ["v2", "mdm", "pair", fx, pairId], queryFn: () => getMatchPair(String(pairId)), enabled: !!pairId, staleTime: 30_000, retry: false });

  const all = clusters.data?.clusters ?? [];
  const open = all.filter((c) => !c.merged);
  const inBand = (c: Cluster, k: string) => { const b = BANDS.find((x) => x.key === k); return !!b && c.best >= b.min && c.best < b.max; };
  const shown = band ? all.filter((c) => inBand(c, band)) : all;
  const bars = BANDS.map((b) => ({ key: b.key, label: bandLabel(b.key), value: all.length ? Math.round((all.filter((c) => inBand(c, b.key)).length / all.length) * 100) : null, delta: null }));

  const d = pair.data;
  const keys = d ? Array.from(new Set([...Object.keys(d.record_a.fields), ...Object.keys(d.record_b.fields)])) : [];
  const val = (f: Record<string, unknown>, k: string) => (f[k] === undefined || f[k] === null ? null : String(f[k]));
  const fields = d ? keys.map((k) => ({ field: k, label: describeField(k) ?? k, a: val(d.record_a.fields, k), b: val(d.record_b.fields, k) })) : [];
  const survivor: Survivor = d && d.default_survivor === d.record_b.key ? "b" : "a";
  // A pick for the other record's value is an override of the survivor's value.
  const overrides: Record<string, string> = {};
  for (const f of fields) { const c = choice[f.field]; if (c && c !== survivor && f[c] !== null) overrides[f.field] = String(f[c]); }
  const pick = (cl: Cluster) => { setSel(cl); setChoice({}); setReason(""); };

  const doMerge = () => d && act(() => mergePair(d.id, { survivor: d.default_survivor, overrides, reason: reason.trim() || t("Merged by a steward") }).then((r) => { setSel(null); return r; }), t("Pair merged"));
  const doBulk = async () => {
    setBulk(false);
    await act(() => bulkMergePairs({ min_score: 0.95, reason: reason.trim() || t("Bulk merge by a steward"), domain }), (r) => t("{n} pairs merged", { n: r.merged }));
  };

  if (clusters.isLoading) return <Skeleton lines={8} label={t("Loading clusters")} />;
  if (clusters.isError) return <ErrorState heading={t("Clusters could not be loaded")} retryLabel={t("Try again")} onRetry={() => void clusters.refetch()} />;
  if (all.length === 0) return <EmptyState heading={t("No clusters found")} body={t("No duplicate clusters were found for this object.")} />;
  const top = open.filter((c) => c.best >= 0.95).length;

  return (
    <div className="mx-col">
      <Card title={t("Score distribution")} sub={t("Share of clusters by best pair score. Select a band to filter the list.")} action={<Button title={can("approve") ? undefined : roleReason("approve")} variant="secondary" disabled={busy || top === 0 || !can("approve")} onClick={() => setBulk(true)}>{t("Merge {n} clusters at 95% and above", { n: top })}</Button>}>
        <ToneBars items={bars} naLabel={t("n/a")} lineLabel={t("Clusters by score band")} selected={band} onSelect={(k) => setBand(band === k ? null : k)} />
      </Card>
      <Card title={t("Clusters")} sub={t("{n} open of {m}", { n: open.length, m: all.length })}>
        <DataTable<Cluster>
          label={t("Match clusters")}
          rows={shown}
          rowKey={(c) => c.id}
          selected={sel?.id}
          onSelect={pick}
          columns={[
            { key: "m", label: t("Records"), render: (c) => c.members.map((m) => m.key).join(", ") },
            { key: "n", label: t("Name"), render: (c) => c.members[0]?.text ?? "" },
            { key: "s", label: t("Best score"), align: "end", sort: (c) => c.best, render: (c) => pct(c.best) },
            { key: "st", label: t("State"), render: (c) => (c.merged ? t("Merged") : t("Open")) },
          ]}
        />
      </Card>
      {sel && (
        <Card title={t("Compare {a} and {b}", { a: d?.a ?? sel.members[0]?.key ?? "", b: d?.b ?? sel.members[1]?.key ?? "" })} sub={t("Pick the value to keep for each field that differs.")}>
          {pair.isLoading ? <Skeleton lines={6} label={t("Loading the pair")} /> : pair.isError || !d ? <ErrorState heading={t("The pair could not be loaded")} retryLabel={t("Try again")} onRetry={() => void pair.refetch()} /> : (
            <div className="mx-col">
              <PairCompare
                fields={fields}
                headA={d.record_a.key}
                headB={d.record_b.key}
                differsLabel={t("Differs")}
                blankLabel={t("Blank")}
                pickLabel={(label, side) => t("Keep {side} for {f}", { side: side === "a" ? t("record A") : t("record B"), f: label })}
                choice={choice}
                onChoose={(f, s) => setChoice({ ...choice, [f]: s })}
              />
              <Field label={t("Reason for the audit trail")}><Input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
              <Button title={can("approve") ? undefined : roleReason("approve")} variant="primary" disabled={busy || sel.merged || d.same_cluster || !can("approve")} onClick={() => void doMerge()}>{t("Merge this pair")}</Button>
            </div>
          )}
        </Card>
      )}
      <Confirm open={bulk} title={t("Merge {n} clusters at 95% and above?", { n: top })} confirmLabel={t("Confirm")} cancelLabel={t("Cancel")} danger onConfirm={() => void doBulk()} onCancel={() => setBulk(false)}>
        <Field label={t("Reason for the audit trail")}><Input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      </Confirm>
    </div>
  );
}
