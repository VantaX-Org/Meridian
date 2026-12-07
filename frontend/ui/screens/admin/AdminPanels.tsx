"use client";

import type { ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { detectZObjectsNow } from "@/lib/api/z-objects";
import { downloadDiagnostics } from "@/lib/api/v2/enterprise";
import { isForbidden } from "@/lib/v2/denied";
import { useApiKeys, useLicence, useUserAdoption } from "@/lib/v2/admin-queries";
import { useDiagnostics } from "@/lib/v2/enterprise-queries";
import { useZRegistry } from "@/lib/v2/sys-queries";
import { t } from "@/lib/v2/i18n";
import { Badge, BarList, Button, Card, DataTable, DeniedState, EmptyState, ErrorState, FieldChip, Skeleton, StatTile, useToast } from "@/ui/kit";
import { statusOf } from "@/lib/v2/status-vocab";
import { day } from "./ops/shared";

interface Q { isLoading: boolean; isError: boolean; error?: unknown; refetch: () => unknown }

/** One card whose body waits for its read, says so when it is denied or failed, and otherwise shows the rows. */
export function Panel({ title, sub, action, q, children }: { title: string; sub?: string; action?: ReactNode; q: Q; children: ReactNode }) {
  return (
    <Card title={title} sub={sub} action={action}>
      {q.isLoading ? <Skeleton lines={3} label={t("Loading {screen}", { screen: title })} />
        : isForbidden(q.error) ? <DeniedState />
        : q.isError ? <ErrorState heading={t("This could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />
        : children}
    </Card>
  );
}

/** Sign-ins over the adoption window, one bar per person, from GET /users/adoption. */
export function SigninsPanel() {
  const q = useUserAdoption();
  const users = [...(q.data?.users ?? [])].sort((a, b) => b.signins_30d - a.signins_30d).slice(0, 8);
  return (
    <Panel title={t("Sign-ins")} sub={t("Last {n} days, per person.", { n: q.data?.window_days ?? 30 })} q={q}>
      {users.length === 0 ? <EmptyState heading={t("No one has signed in yet")} /> : (
        <BarList label={t("Sign-ins per person")} items={users.map((u) => ({ id: u.id, label: u.name ?? u.email, value: u.signins_30d, display: String(u.signins_30d) }))} />
      )}
    </Panel>
  );
}

/** Custom (Z) objects found in the SAP system, from the registry, with a button that looks for new ones now. */
export function CustomObjectsPanel() {
  const q = useZRegistry();
  const qc = useQueryClient();
  const toast = useToast();
  const detect = async () => {
    try { await detectZObjectsNow(); toast(t("Looking for custom objects. Check back in a minute."), "good"); void qc.invalidateQueries({ queryKey: ["v2"] }); } catch { toast(t("The search could not start."), "bad"); }
  };
  const rows = q.data?.entries ?? [];
  return (
    <Panel title={t("Custom objects")} sub={t("{n} registered", { n: q.data?.total ?? 0 })} q={q}
      action={<Button variant="secondary" title={t("Look for new custom objects in the latest run")} onClick={detect}>{t("Look for new")}</Button>}>
      {rows.length === 0 ? <EmptyState heading={t("No custom objects registered")} body={t("They are registered when a run finds Z tables or fields.")} /> : (
        <DataTable label={t("Custom objects")} rows={rows.slice(0, 50)} rowKey={(r) => r.id} height={240}
          columns={[
            { key: "n", label: t("Object"), render: (r) => <FieldChip code={r.object_name} description={r.description ?? r.category} /> },
            { key: "m", label: t("Module"), render: (r) => r.module },
            { key: "s", label: t("Status"), render: (r) => <Badge tone={statusOf(r.status).tone}>{r.status}</Badge> },
            { key: "o", label: t("Owner"), render: (r) => r.owner ?? "" },
          ]} />
      )}
    </Panel>
  );
}

/** What support would see: the diagnostics summary as the server sends it, and the zip to download. */
export function DiagnosticsPanel() {
  const q = useDiagnostics();
  const toast = useToast();
  const entries = Object.entries(q.data ?? {}).filter(([, v]) => ["string", "number", "boolean"].includes(typeof v)).slice(0, 8);
  return (
    <Panel title={t("Diagnostics")} sub={t("What support sees when you send them the bundle.")} q={q}
      action={<Button variant="secondary" title={t("Download the diagnostics bundle as a zip")} onClick={() => downloadDiagnostics().catch(() => toast(t("The bundle could not be downloaded."), "bad"))}>{t("Download bundle")}</Button>}>
      {entries.length === 0 ? <EmptyState heading={t("The server sent no summary")} /> : (
        <ul className="mx-chips" aria-label={t("Diagnostics summary")}>
          {entries.map(([k, v]) => <li key={k}><code>{k}</code> {String(v)}</li>)}
        </ul>
      )}
    </Panel>
  );
}

/** API keys: who made them, what state they are in, when last used. Creating and revoking is in Integrations. */
export function ApiKeysPanel({ manageHref = "/admin/apikeys" }: { manageHref?: string }) {
  const q = useApiKeys();
  const rows = q.data ?? [];
  return (
    <Panel title={t("API keys")} sub={t("{n} keys", { n: rows.length })} q={q}
      action={<Button variant="secondary" href={manageHref} title={t("Create or revoke API keys")}>{t("Manage keys")}</Button>}>
      {rows.length === 0 ? <EmptyState heading={t("No API keys yet")} /> : (
        <DataTable label={t("API keys")} rows={rows} rowKey={(r) => r.id} height={220}
          columns={[
            { key: "n", label: t("Name"), render: (r) => r.name },
            { key: "p", label: t("Key"), render: (r) => <code>{r.key_prefix}</code> },
            { key: "s", label: t("Status"), render: (r) => <Badge tone={statusOf(r.status).tone}>{r.status}</Badge> },
            { key: "u", label: t("Last used"), render: (r) => (r.last_used_at ? day(r.last_used_at) : t("Never")) },
          ]} />
      )}
    </Panel>
  );
}

/** The licence: tier, days left and seats used. */
export function LicencePanel() {
  const q = useLicence();
  const l = q.data;
  return (
    <Panel title={t("Licence")} sub={l?.company_name} q={q}>
      {!l ? <EmptyState heading={t("No licence information")} /> : (
        <div className="mx-chips">
          <StatTile label={t("Tier")} value={l.tier ?? l.status} />
          <StatTile label={t("Days left")} value={l.days_remaining ?? t("None")} />
          <StatTile label={t("Seats used")} value={l.seats != null ? `${l.seats_used ?? 0} / ${l.seats}` : String(l.seats_used ?? 0)} />
        </div>
      )}
    </Panel>
  );
}
