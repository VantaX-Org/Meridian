"use client";

/** What was stored for one extraction: when it was sealed, its digest, whether it still matches, what was erased, and signed-off records edited in SAP. */
import { useQuery } from "@tanstack/react-query";
import { getSnapshotManifest, getSourceGuardRuns } from "@/lib/api/v2/replay";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { formatDate, formatInt } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { Badge, Button, Card, EmptyState, ErrorState, Skeleton, StatTile } from "@/ui/kit";

const notFound = (e: unknown) => (e as { response?: { status?: number } } | null)?.response?.status === 404;

function Guard({ versionId }: { versionId: string }) {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["v2", "source-guard", fx], queryFn: () => getSourceGuardRuns() });
  if (q.isPending) return <Skeleton lines={2} label={t("Loading the source check")} />;
  if (q.isError || !q.data) return <ErrorState heading={t("The source check could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;
  const run = q.data.items.find((r) => r.version_id === versionId && r.status === "done");
  if (!run) return <p className="mx-muted">{t("No check of signed-off records was made for this extraction.")}</p>;
  return (
    <div className="mx-col">
      {run.flagged > 0
        ? <p>{t("{n, plural, one {# signed-off record was edited in SAP since its decision} other {# signed-off records were edited in SAP since their decision}}", { n: run.flagged })}{" "}
          <Button variant="secondary" href={withFixture("/work/queues?review=source_edit", fx)}>{t("Review them")}</Button></p>
        : <p>{t("No signed-off record was edited in SAP since its decision.")}</p>}
      {run.field_detail ? <p className="mx-muted">{run.field_detail === "full" ? t("Field detail: full") : run.field_detail === "partial" ? t("Field detail: partial") : t("Field detail: none")}{run.flagged_judged ? ` ${t("{n, plural, one {# review opened because the judged field was changed} other {# reviews opened because the judged field was changed}}", { n: run.flagged_judged })}` : ""}</p> : null}
      {run.tables_not_compared.length ? <p className="mx-muted">{t("Not checked: {tables}", { tables: run.tables_not_compared.join(", ") })}</p> : null}
    </div>
  );
}

export function StoredData({ versionId }: { versionId: string }) {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["v2", "manifest", versionId, fx], queryFn: () => getSnapshotManifest(versionId), retry: false });
  const body = q.isPending ? <Skeleton lines={3} label={t("Loading the stored data")} />
    : q.isError && notFound(q.error) ? <EmptyState heading={t("This extraction was stored before digests were kept")} body={t("It cannot be proven unchanged, and signed-off records cannot be checked against it.")} />
    : q.isError || !q.data ? <ErrorState heading={t("The stored data could not be read")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
    : (() => {
      const m = q.data;
      const erased = m.events.filter((e) => e.event === "erased");
      return (
        <div className="mx-col">
          <dl className="mx-tiles">
            <StatTile label={t("Sealed")} value={formatDate(m.sealed_at, "date")} note={m.extraction_mode === "delta" ? t("Changes only") : t("Full pull")} />
            <StatTile label={t("Tables")} value={formatInt(m.table_count)} />
            <StatTile label={t("Rows")} value={formatInt(m.row_count)} />
          </dl>
          <p>{t("Digest")} <code className="mx-code" title={m.manifest_sha256}>{m.manifest_sha256.slice(0, 12)}</code>{" "}
            {m.purged ? <Badge tone="neutral">{t("Purged")}</Badge>
              : m.last_verified === null ? <Badge tone="neutral">{t("Not verified yet")}</Badge>
              : m.last_verified.ok ? <Badge tone="go">{t("Last verified {date}: unchanged", { date: formatDate(m.last_verified.at, "date") })}</Badge>
              : <Badge tone="stop">{t("A stored table no longer matches its digest")}</Badge>}</p>
          {erased.length ? <ul className="mx-list" aria-label={t("Erasures")}>{erased.map((e, i) => <li key={i}>{t("Records erased on request from {n, plural, one {# table} other {# tables}} on {date}", { n: Number((e.detail as { tables?: number } | null)?.tables ?? 1), date: formatDate(e.at, "date") })}</li>)}</ul> : null}
          {m.extraction_mode === "delta" ? <Guard versionId={versionId} /> : null}
        </div>
      );
    })();
  return <Card title={t("Stored data")} sub={t("What was kept from the latest pull, and proof it has not changed.")}>{body}</Card>;
}
