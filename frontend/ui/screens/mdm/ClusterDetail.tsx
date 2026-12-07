"use client";

import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { getDuplicateCluster } from "@/lib/api/v2/insights";
import { getClusterGraph } from "@/lib/api/v2/mdm-extra";
import { t } from "@/lib/v2/i18n";
import { DataTable, EmptyState, ErrorState, FieldChip, Sheet, Skeleton, StatTile } from "@/ui/kit";
import { pct } from "./shared";

/** One duplicate cluster: members, pair scores against the thresholds, and the survivor the graph suggests. */
export function ClusterDetail({ domain, goldenId, onClose }: { domain: string; goldenId: string | null; onClose: () => void }) {
  const fx = useFixture();
  const id = goldenId ?? "";
  const dup = useQuery({ queryKey: ["v2", "mdm", "dup-cluster", fx, domain, id], queryFn: () => getDuplicateCluster(domain, id), enabled: !!goldenId, retry: false });
  const graph = useQuery({ queryKey: ["v2", "mdm", "cluster-graph", fx, id], queryFn: () => getClusterGraph(id), enabled: !!goldenId, retry: false });
  const th = dup.data?.thresholds;
  const survivor = graph.data?.nodes.find((n) => n.is_survivor)?.key;
  const band = (s: number) => (!th ? "" : s >= th.auto_merge ? t("Merges without review") : s >= th.review_floor ? t("Needs review") : t("Below the review floor"));
  const pairs = (dup.data?.edges ?? []).filter((e) => e.label !== "");
  return (
    <Sheet open={!!goldenId} onClose={onClose} label={t("Cluster detail")} closeLabel={t("Close")}>
      {dup.isError ? <ErrorState heading={t("Cluster detail could not be loaded")} retryLabel={t("Try again")} onRetry={() => void dup.refetch()} /> : !dup.data ? <Skeleton label={t("Loading the cluster")} /> : (
        <>
          {th && (
            <dl className="mx-tiles">
              <StatTile label={t("Auto-merge from")} value={pct(th.auto_merge)} />
              <StatTile label={t("Review floor")} value={pct(th.review_floor)} />
              <StatTile label={t("Suggested survivor")} value={survivor ?? t("None suggested")} />
            </dl>
          )}
          {dup.data.nodes.length === 0 ? <EmptyState heading={t("No members in this cluster")} body={t("Run matching again to rebuild this cluster.")} /> : (
            <DataTable
              label={t("Cluster members")}
              rows={dup.data.nodes}
              rowKey={(n) => n.id}
              columns={[
                { key: "r", label: t("Record"), render: (n) => <FieldChip code={n.label || n.id} /> },
                { key: "s", label: t("Survivor"), render: (n) => (n.id === survivor || n.label === survivor ? t("Suggested survivor") : "") },
              ]}
            />
          )}
          {pairs.length > 0 && (
            <DataTable
              label={t("Match scores")}
              rows={pairs}
              rowKey={(e) => `${e.source}-${e.target}`}
              columns={[
                { key: "a", label: t("Record A"), render: (e) => <FieldChip code={e.source} /> },
                { key: "b", label: t("Record B"), render: (e) => <FieldChip code={e.target} /> },
                { key: "sc", label: t("Score"), align: "end", sort: (e) => Number(e.label), render: (e) => pct(Number(e.label)) },
                { key: "d", label: t("Decision"), render: (e) => band(Number(e.label)) },
              ]}
            />
          )}
        </>
      )}
    </Sheet>
  );
}
