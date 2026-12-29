"use client";

import { useState } from "react";
import { placeLegalHold, releaseLegalHold } from "@/lib/api/v2/admin";
import type { LegalHold } from "@/lib/api/retention";
import { RoleNote, useCan } from "@/lib/permissions";
import { useLegalHolds } from "@/lib/v2/admin-queries";
import { useVersionsPage } from "@/lib/v2/runs-queries";
import { t } from "@/lib/v2/i18n";
import { Button, Card, Confirm, DataTable, EmptyState, ErrorState, Field, Select, Skeleton, Textarea } from "@/ui/kit";
import { Row, useAct, when } from "./shared";

/** Legal holds: while one is active no purge (one run, the nightly task, the whole-tenant purge) deletes what it covers. */
export function LegalHolds() {
  const holds = useLegalHolds();
  const versions = useVersionsPage({ limit: 100, include_archived: true });
  const may = useCan()("manage_settings");
  const { run, busy } = useAct("settings");
  const [scope, setScope] = useState<"tenant" | "version">("tenant");
  const [versionId, setVersionId] = useState("");
  const [reason, setReason] = useState("");
  const [releasing, setReleasing] = useState<LegalHold | null>(null);
  const [why, setWhy] = useState("");
  const items = holds.data ?? [];
  const label = (id: string | null) => {
    const v = versions.data?.versions.find((x) => x.id === id);
    return v ? (v.label ?? when(v.run_at)) : id ?? "";
  };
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
            { key: "scope", label: t("Covers"), render: (r) => (r.scope === "tenant" ? t("Whole tenant") : t("Run {name}", { name: label(r.version_id) })) },
            { key: "reason", label: t("Reason"), render: (r) => r.reason },
            { key: "placed", label: t("Placed"), render: (r) => `${when(r.placed_at)} · ${r.placed_by ?? ""}`, sort: (r) => r.placed_at },
            { key: "state", label: t("Status"), render: (r) => (r.released_at ? t("Released {when}: {why}", { when: when(r.released_at), why: r.release_reason ?? "" }) : t("Active")) },
            { key: "act", label: "", render: (r) => (r.released_at ? "" : (
              <Button disabled={!may || busy} title={may ? undefined : t("Your role cannot change settings.")} onClick={() => { setWhy(""); setReleasing(r); }}>{t("Release")}</Button>
            )) },
          ]} />
      )}
      <Row>
        <Field label={t("Hold on")}>
          <Select value={scope} onChange={(e) => setScope(e.target.value as "tenant" | "version")}
            options={[{ value: "tenant", label: t("Whole tenant") }, { value: "version", label: t("One run") }]} />
        </Field>
        {scope === "version" ? (
          <Field label={t("Run")}>
            <Select value={versionId} onChange={(e) => setVersionId(e.target.value)}
              options={[{ value: "", label: t("Choose a run") }, ...(versions.data?.versions ?? []).map((v) => ({ value: v.id, label: v.label ?? when(v.run_at) }))]} />
          </Field>
        ) : null}
        <Field label={t("Reason")} hint={t("Required. It is kept with the hold and in the audit log.")}>
          <Textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={2} />
        </Field>
        <Button variant="primary" disabled={!may || busy || !ready} title={may ? undefined : t("Your role cannot change settings.")} onClick={() => void place()}>{t("Place hold")}</Button>
      </Row>
      <RoleNote may={may} action="manage_settings" />
      <Confirm open={releasing !== null} danger title={t("Release this legal hold?")} confirmLabel={t("Release hold")} cancelLabel={t("Cancel")}
        onConfirm={() => { if (why.trim()) void release(); }} onCancel={() => setReleasing(null)}>
        <p>{t("Purges that this hold stopped can delete the data again, the next time they run.")}</p>
        <Field label={t("Reason for releasing")} hint={t("Required.")}>
          <Textarea value={why} onChange={(e) => setWhy(e.target.value)} rows={2} />
        </Field>
      </Confirm>
    </Card>
  );
}
