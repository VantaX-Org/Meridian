"use client";

import { useState } from "react";
import { placeLegalHold, releaseLegalHold } from "@/lib/api/v2/admin";
import type { LegalHold } from "@/lib/api/retention";
import { RoleNote, useCan } from "@/lib/permissions";
import { useLegalHolds } from "@/lib/v2/admin-queries";
import { useVersionHead, useVersionsPage } from "@/lib/v2/runs-queries";
import { t } from "@/lib/v2/i18n";
import { Button, Card, Confirm, DataTable, EmptyState, ErrorState, Field, Input, Select, Skeleton, Textarea } from "@/ui/kit";
import { Row, useAct, when } from "./shared";

/** The name of a held run: its label, else its date, read by id so a run beyond the picker's page still has one. */
function RunName({ id }: { id: string | null }) {
  const head = useVersionHead(id ?? "");
  const v = head.data;
  return <>{v ? (v.label ?? when(v.run_at)) : (id ?? "").slice(0, 8)}</>;
}

/** Legal holds: while one is active no purge (one run, the nightly task, the whole-tenant purge) deletes what it covers. */
export function LegalHolds() {
  const holds = useLegalHolds();
  const [limit, setLimit] = useState(100);
  const [find, setFind] = useState("");
  const versions = useVersionsPage({ limit, include_archived: true });
  const may = useCan()("manage_settings");
  const { run, busy } = useAct("settings");
  const [scope, setScope] = useState<"tenant" | "version">("tenant");
  const [versionId, setVersionId] = useState("");
  const [reason, setReason] = useState("");
  const [releasing, setReleasing] = useState<LegalHold | null>(null);
  const [tried, setTried] = useState(false);
  const [why, setWhy] = useState("");
  const items = holds.data ?? [];
  const runs = (versions.data?.versions ?? []).filter((v) => `${v.label ?? ""} ${v.run_at}`.toLowerCase().includes(find.trim().toLowerCase()));
  const moreRuns = (versions.data?.total ?? 0) > limit;
  const ready = reason.trim() !== "" && (scope === "tenant" || versionId !== "");
  const place = async () => {
    const r = await run(() => placeLegalHold({ scope, ...(scope === "version" ? { version_id: versionId } : {}), reason: reason.trim() }), t("Legal hold placed."));
    if (r) { setReason(""); setVersionId(""); }
  };
  const release = async () => {
    if (!releasing) return;
    const id = releasing.id;
    setReleasing(null);
    const r = await run(() => releaseLegalHold(id, why.trim()), t("Legal hold released."));
    if (r) setWhy("");
  };
  return (
    <Card title={t("Legal holds")} sub={t("{n} active", { n: items.filter((h) => !h.released_at).length })}>
      <p className="mx-muted">{t("While a hold is active, no purge deletes what it covers: not a run you delete, not the nightly retention task, not a whole-tenant purge. Reports and audit entries are kept while any hold is active.")}</p>
      {holds.isLoading ? <Skeleton label={t("Loading legal holds")} lines={3} /> : holds.isError ? (
        <ErrorState request={t("Legal holds")} retryLabel={t("Try again")} onRetry={() => void holds.refetch()} />
      ) : items.length === 0 ? <EmptyState heading={t("No legal holds.")} body={t("Place one before a purge could remove data that is under litigation.")} /> : (
        <DataTable label={t("Legal holds")} rows={items} rowKey={(r) => r.id} height={260}
          columns={[
            { key: "scope", label: t("Covers"), render: (r) => (r.scope === "tenant" ? t("Whole tenant") : <>{t("Run")} <RunName id={r.version_id} /></>) },
            { key: "reason", label: t("Reason"), render: (r) => r.reason },
            { key: "placed", label: t("Placed"), render: (r) => `${when(r.placed_at)} · ${r.placed_by ?? ""}`, sort: (r) => r.placed_at },
            { key: "state", label: t("Status"), render: (r) => (r.released_at ? t("Released {when}: {why}", { when: when(r.released_at), why: r.release_reason ?? "" }) : t("Active")) },
            { key: "act", label: "", render: (r) => (r.released_at ? "" : (
              <Button disabled={!may || busy} title={may ? undefined : t("Your role cannot change settings.")} onClick={() => { setWhy(""); setTried(false); setReleasing(r); }}>{t("Release")}</Button>
            )) },
          ]} />
      )}
      <Row>
        <Field label={t("Hold on")}>
          <Select value={scope} onChange={(e) => setScope(e.target.value as "tenant" | "version")}
            options={[{ value: "tenant", label: t("Whole tenant") }, { value: "version", label: t("One run") }]} />
        </Field>
        {scope === "version" ? (
          <Field label={t("Run")} hint={moreRuns ? t("Showing {n} of {total} runs. Search or show more.", { n: limit, total: versions.data?.total ?? 0 }) : undefined}>
            <Input value={find} onChange={(e) => setFind(e.target.value)} placeholder={t("Search runs")} aria-label={t("Search runs")} />
            <Select value={versionId} onChange={(e) => setVersionId(e.target.value)}
              options={[{ value: "", label: t("Choose a run") }, ...runs.map((v) => ({ value: v.id, label: v.label ?? when(v.run_at) }))]} />
            {moreRuns ? <Button onClick={() => setLimit(limit + 100)}>{t("Show more runs")}</Button> : null}
          </Field>
        ) : null}
        <Field label={t("Reason")} hint={t("Required. It is kept with the hold and in the audit log.")}>
          <Textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={2} />
        </Field>
        <Button variant="primary" disabled={!may || busy || !ready} title={may ? undefined : t("Your role cannot change settings.")} onClick={() => void place()}>{t("Place hold")}</Button>
      </Row>
      <RoleNote may={may} action="manage_settings" />
      <Confirm open={releasing !== null} danger title={t("Release this legal hold?")} confirmLabel={t("Release hold")} cancelLabel={t("Cancel")}
        onConfirm={() => { if (why.trim()) void release(); else setTried(true); }} onCancel={() => setReleasing(null)}>
        <p>{t("Purges that this hold stopped can delete the data again, the next time they run.")}</p>
        <p>{t("A different user from the one who placed the hold must release it.")}</p>
        <Field label={t("Reason for releasing")} hint={t("Required.")} error={tried && !why.trim() ? t("A reason is required.") : undefined}>
          <Textarea value={why} onChange={(e) => setWhy(e.target.value)} rows={2} />
        </Field>
      </Confirm>
    </Card>
  );
}
