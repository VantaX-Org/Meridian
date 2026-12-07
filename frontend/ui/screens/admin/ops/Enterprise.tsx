"use client";

import { useCompliance, useMaintenanceWindows, useScimToken, useStatusPage, useThemeSettings } from "@/lib/v2/enterprise-queries";
import { useCan } from "@/ui/screens/admin/common";
import { t } from "@/lib/v2/i18n";
import { Card, Code, DataTable, Badge, StatTile, EmptyState } from "@/ui/kit";
import { statusOf } from "@/lib/v2/status-vocab";
import { ComplianceEditor } from "./ComplianceEditor";
import { MaintenanceEditor } from "./MaintenanceEditor";
import { day, Sec } from "./shared";
import { ThemeEditor } from "./ThemeEditor";


export function Enterprise() {
  const status = useStatusPage();
  const theme = useThemeSettings();
  const comp = useCompliance();
  const scim = useScimToken();
  const manage = useCan()("manage_settings");
  const stored = useMaintenanceWindows(manage);
  const s = status.data;
  // The editor writes the whole stored list, so it edits the stored windows; without manage_settings the status page's list shows.
  const windows = manage && stored.data ? stored.data.windows : s?.maintenance ?? [];
  const c = comp.data;
  return (
    <Sec title={t("Enterprise")} scope="enterprise" q={[status, theme, comp, scim]} context={t("Status page, branding, compliance and provisioning.")}
      facts={[s ? t("Platform status is {s}.", { s: s.status }) : ""]}>
      <dl className="mx-tiles">
        <StatTile label={t("Platform status")} value={s?.status ?? ""} note={t("From the status page")} />
        <StatTile label={t("Uptime")} value={s?.uptime.overall_pct != null ? `${s.uptime.overall_pct}%` : ""} note={t("Last {n} days", { n: s?.uptime.days ?? 0 })} />
        <StatTile label={t("Open incidents")} value={s?.incidents.length ?? 0} note={t("On the status page")} />
      </dl>
      <Card title={t("Components")}>
        <DataTable label={t("Components")} rows={s?.components ?? []} rowKey={(r) => r.id} height={280}
          columns={[
            { key: "id", label: t("Component"), render: (r) => <Code code={r.id} description={r.label} /> },
            { key: "status", label: t("Status"), render: (r) => <Badge tone={statusOf(r.status).tone}>{statusOf(r.status).word}</Badge> },
            { key: "lat", label: t("Latency"), align: "end", render: (r) => (r.latency_ms == null ? "" : t("{n} ms", { n: r.latency_ms })) },
          ]} />
      </Card>
      <Card title={t("Maintenance windows")}>
        {windows.length === 0 ? <EmptyState heading={t("No maintenance is planned.")} body={t("Add a maintenance window to tell users in advance.")} /> : null}
        <MaintenanceEditor windows={windows} />
      </Card>
      <Card title={t("Branding")}>
        {theme.data ? <ThemeEditor key={`${theme.data.updated_at}`} theme={theme.data} /> : null}
      </Card>
      <Card title={t("Retention and residency")} sub={c ? day(c.generated_at) : ""}>
        <DataTable label={t("Retention families")} rows={c?.retention.families ?? []} rowKey={(r) => r.family} height={200}
          columns={[
            { key: "f", label: t("Data"), render: (r) => <Code code={r.family} description={r.label} /> },
            { key: "d", label: t("Kept for days"), align: "end", render: (r) => (r.days == null ? t("For ever") : r.days) },
          ]} />
        <ComplianceEditor key={(c?.retention.families ?? []).map((f) => f.days).join(",")} families={c?.retention.families ?? []} />
      </Card>
      <Card title={t("SCIM provisioning")}>
        <p>{scim.data?.configured ? t("Token {p} is active.", { p: scim.data.token_prefix ?? "" }) : t("No SCIM token is set.")}</p>
        <p className="mx-muted">{scim.data?.base_url}</p>
      </Card>
    </Sec>
  );
}
