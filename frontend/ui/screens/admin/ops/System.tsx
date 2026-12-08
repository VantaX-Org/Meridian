"use client";

import { downloadDiagnostics } from "@/lib/api/v2/enterprise";
import { useDoctor, useHealth, useUpdateStatus } from "@/lib/v2/admin-queries";
import { t } from "@/lib/v2/i18n";
import { Button, Card, Code, DataTable, Badge, EmptyState, StatTile, useSheet, ExportMenu } from "@/ui/kit";
import { statusOf } from "@/lib/v2/status-vocab";
import { Sec, when } from "./shared";



/** System health. The update block is display only: Meridian never starts an update from this screen. */
export function System() {
  const sheet = useSheet();
  const doc = useDoctor();
  const upd = useUpdateStatus();
  const health = useHealth();
  const items = doc.data?.items ?? [];
  const bad = items.filter((i) => i.status !== "ok").length;
  const u = upd.data;
  return (
    <Sec title={t("System")} scope="system" q={[doc, upd, health]} context={t("Health checks, version and support bundle.")}
      facts={[bad ? t("{n} health checks need attention.", { n: bad }) : t("All health checks pass.")]}
      actions={<ExportMenu formats={[{ id: "bundle", label: t("Diagnostics bundle"), hint: t("Health, versions and recent errors") }]} onExport={() => downloadDiagnostics()} />}>
      <dl className="mx-tiles">
        <StatTile label={t("Version")} value={u?.current_version ?? health.data?.version ?? ""} note={u?.update_available ? t("Update {v} is available", { v: u.latest_version }) : t("Up to date")} />
        <StatTile label={t("Checks needing attention")} value={bad} note={t("of {n} checks", { n: items.length })} />
        <StatTile label={t("Last checked")} value={doc.data ? when(doc.data.last_checked) : ""} note={t("Latest health check run")} />
      </dl>
      <Card title={t("Health checks")} action={<Button variant="ghost" onClick={() => sheet.open("update")}>{t("Version details")}</Button>}>
        {items.length === 0 ? <EmptyState heading={t("No checks recorded yet.")} /> : (
          <DataTable label={t("Health checks")} rows={items} rowKey={(r) => r.id} height={320}
            columns={[
              { key: "id", label: t("Check"), render: (r) => <Code code={r.id} description={r.label} /> },
              { key: "status", label: t("Status"), render: (r) => <Badge tone={statusOf(r.status).tone}>{statusOf(r.status).word}</Badge> },
              { key: "detail", label: t("Detail"), render: (r) => r.detail ?? "" },
            ]} />
        )}
      </Card>
    </Sec>
  );
}
